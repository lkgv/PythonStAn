"""Structural validation and an optional source-only upstream selection interface.

A selection never turns a possible class entry into an observed activation.
Sketches identify source sites. They have no field for a proposed target,
runtime authority or keyword values.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from types import MappingProxyType

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import need
from pythonstan.tcb_core.gates.indirection_v31.p03_support import _span, first, terminal

BIND = frozenset({"bind", "possible-bind", "actual"})
CALL = frozenset(
    {
        "argument-completion",
        "producer-object",
        "runtime-class",
        "allocate",
        "capture-actual",
        "capture-call",
        "carrier",
        "class-entry",
        "consumer-entry",
        "consumer-object",
        "factory-entry",
        "holder-result",
        "invoke-class",
        "invoke-allocator",
        "invoke-initializer",
        "keyword",
        "keyword-spread",
        "mapping-constructor",
        "mapping-copy",
        "mapping-pack",
        "mapping-update",
        "operand",
        "positional-spread",
        "producer",
        "sequence-copy",
        "starred-element",
        "super",
    }
)
PHYSICAL = MappingProxyType(
    {
        "IRCallStmt": BIND | CALL,
        "IRClassDef": BIND | {"declaration", "receiver-c3", "base", "class-template"},
        "IRFuncDef": BIND | {"declaration", "method", "consumer-template"},
        "IRCopyVar": frozenset({"alias", "copy"}),
        "IRImportStmt": frozenset({"import", "wildcard-export"}),
        "IRLoadAttr": frozenset(
            {
                "runtime-class",
                "selector-load",
                "qualified",
                "class-holder",
                "factory-member",
                "consumer-member",
                "object-allocator",
                "load-field",
                "load-pack",
            }
        ),
        "IRLoadSubscr": frozenset({"pack-member"}),
        "IRStoreAttr": frozenset({"selector-store", "store-field"}),
        "IRStoreSubscr": frozenset({"mapping-update"}),
        "IRBinOp": frozenset({"has-key", "lacks-key"}),
        "IRAllocObj": frozenset({"mapping-pack", "pos-pack", "operand"}),
        "IRAssignConst": frozenset({"literal"}),
        "IRReturnStmt": frozenset({"return"}),
    }
)


def verify(world, rows):
    counts = Counter()
    seen = set()
    for r in rows:
        key = (r.statement, r.target, r.runtime, r.producer, r.consumer, r.carrier_site)
        need(key not in seen, "duplicate_route")
        seen.add(key)
        need((r.level == "open") == ("existential-arguments" in r.gaps), "conditional_arity")
        need(
            r.level in ("open", "feasible")
            and r.family in ("Delayed.linked", "Delayed.producer", "Delayed.template"),
            "record_category",
        )
        need(not (r.open_pos or r.open_kw) or r.level == "open", "concealed_shape")
        need(
            len(world.keys.get(r.runtime, ())) == 1 and len(world.keys.get(r.target, ())) == 1,
            "target_identity",
        )
        need(
            r.order
            and r.order[0] == r.runtime
            and r.order[-1] == "builtins.object"
            and len(r.order) == len(set(r.order)),
            "runtime_order",
        )
        host, terminal_op = world.layout[r.statement]
        need(
            terminal(terminal_op) and host.qualname == r.caller and _span(terminal_op) == r.span,
            "call_position",
        )
        need(terminal_op.stmt_id not in host.compiler_only_dispatch_ids, "implicit_terminal")
        need(r.path[-1] == ("invoke-" + r.endpoint, r.statement, r.target), "terminal_identity")
        steps = defaultdict(list)
        for p in r.path:
            need(p.site in world.layout, "unknown_site")
            u, st = world.layout[p.site]
            need(u.module_qualname not in world.tainted, "tainted_scope")
            need(p.operation in PHYSICAL.get(type(st).__name__, ()), "physical_" + p.operation)
            steps[p.operation].append(p)
            if p.operation in (
                "declaration",
                "receiver-c3",
                "method",
                "consumer-template",
                "class-template",
            ):
                need(world.units[st.child_scope_id].qualname == p.symbol, "bad_declaration")
            if p.operation in ("store-field", "load-field", "load-pack"):
                need(st.attr_name == p.symbol and st.base_var == first(u), "field_identity")
            if p.operation in ("load-field", "load-pack"):
                need(u is host, "foreign_consumer_field")
            counts[p.operation] += 1
        need(any(p.symbol == r.runtime for p in steps["receiver-c3"]), "runtime_declaration")
        need(
            any(p.site == r.carrier_site and p.symbol == r.carrier for p in steps["carrier"]),
            "carrier_site",
        )
        need(steps["load-field"] and steps["load-pack"], "unlinked_vector")
        labels = {p.symbol for p in steps["store-field"]}
        need(
            all(p.symbol in labels for p in steps["load-field"] + steps["load-pack"]),
            "unlinked_store",
        )
        writers = {world.layout[p.site][0].scope_id for p in steps["store-field"]}
        need(len(writers) == 1, "mixed_producers")
        if r.producer is None:
            need(
                r.family == "Delayed.template"
                and not r.consumer
                and r.level == "open"
                and "external-class-entry" in r.gaps
                and len(steps["class-template"]) == 1,
                "unproved_external_entry",
            )
        else:
            need(
                r.family != "Delayed.template"
                and any(
                    p.site == r.producer
                    for k in ("producer", "class-entry", "factory-entry")
                    for p in steps[k]
                ),
                "origin_site",
            )
        if r.consumer is None:
            need(
                "consumer-entry" in r.gaps and len(steps["consumer-template"]) == 1,
                "unproved_consumer_entry",
            )
        else:
            need(
                r.family == "Delayed.linked"
                and any(p.site == r.consumer for p in steps["consumer-entry"]),
                "consumer_site",
            )
        if r.open_pos or r.open_kw:
            need(len(steps["argument-completion"]) == 1, "completion_missing")
            info = steps["argument-completion"][0]
            count, names = json.loads(info.symbol)
            need(
                info.site == r.statement
                and type(count) is int
                and count >= r.minimum
                and (count == r.minimum or r.open_pos),
                "completion_arity",
            )
            need(
                names == sorted(set(names))
                and set(r.keywords).issubset(names)
                and (tuple(names) == r.keywords or r.open_kw),
                "completion_keywords",
            )
        else:
            need(not steps["argument-completion"], "unexpected_completion")
        if r.endpoint in ("initializer", "allocator"):
            binding = "possible-bind" if r.open_pos or r.open_kw else "bind"
            need(
                any(p.symbol == r.target and p.site == r.statement for p in steps[binding]),
                "target_bind",
            )
            label = "__init__" if r.endpoint == "initializer" else "__new__"
            first_owner = next(
                (name for name in r.order if label in world.index.writes.get(name, ())), None
            )
            method = world.index.direct(first_owner, label) if first_owner else None
            need(method and method.target.qualname == r.target, "dispatch_shadowed")
            need(any(p.symbol == r.target for p in steps["method"]), "method_missing")
        else:
            need(r.endpoint == "class" and r.target == r.runtime, "invoked_identity")
    return dict(counts)


@dataclass(frozen=True, slots=True)
class Choice:
    source: str
    site: int
    runtime_declaration: int
    producer: int | None
    carrier: int
    consumer: int | None
    stores: tuple
    loads: tuple
    guards: tuple
    fingerprint: str


@dataclass(frozen=True, slots=True)
class Alternative:
    choice: Choice
    shape: str
    keys: tuple
    open_pos: bool
    open_kw: bool
    gaps: tuple


@dataclass(frozen=True, slots=True)
class Question:
    caller: str
    statement: int
    span: tuple
    alternatives: tuple


@dataclass(frozen=True, slots=True)
class Selection:
    entry: str
    receipts: tuple
    gaps: tuple


def digest(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def alternatives(world, rows):
    verify(world, rows)
    groups = defaultdict(list)
    for r in rows:
        group = (r.statement, r.runtime, r.producer, r.carrier_site, r.consumer)
        groups[group].append(r)
    for group in groups.values():
        row = next(x for x in group if x.endpoint == "class")
        decl = next(
            p.site for p in row.path if p.operation == "receiver-c3" and p.symbol == row.runtime
        )
        stores = tuple(sorted(p.site for p in row.path if p.operation == "store-field"))
        loads = tuple(
            sorted(p.site for p in row.path if p.operation in ("load-field", "load-pack"))
        )
        guards = tuple(
            (p.site, p.operation) for p in row.path if p.operation in ("has-key", "lacks-key")
        )
        fingerprint = digest([asdict(x) for x in sorted(group, key=lambda x: x.endpoint)])
        choice = Choice(
            world.lens.digest,
            row.statement,
            decl,
            row.producer,
            row.carrier_site,
            row.consumer,
            stores,
            loads,
            guards,
            fingerprint,
        )
        option = Alternative(choice, row.level, row.keywords, row.open_pos, row.open_kw, row.gaps)
        yield option, tuple(group)


def questions(world, rows):
    """Return groups, distinguishing competing physical origins from templates."""
    grouped = defaultdict(list)
    for option, group in alternatives(world, rows):
        row = group[0]
        grouped[row.caller, row.statement, row.span].append(option)
    return tuple(Question(*key, tuple(values)) for key, values in sorted(grouped.items()))


def check(world, answer):
    """Replay the source scan from the immutable World. No authority is granted."""
    from pythonstan.tcb_core.gates.indirection_v31.delayed import scan

    need(type(answer) is Choice and answer.source == world.lens.digest, "foreign_sketch")
    need(
        type(answer.site) is int
        and type(answer.runtime_declaration) is int
        and type(answer.carrier) is int,
        "malformed_sketch",
    )
    need(
        all(value is None or type(value) is int for value in (answer.producer, answer.consumer)),
        "malformed_sketch",
    )
    need(
        all(
            type(a) is tuple and all(type(v) is int for v in a)
            for a in (answer.stores, answer.loads)
        ),
        "malformed_sketch",
    )
    need(
        type(answer.guards) is tuple
        and all(
            type(x) is tuple and len(x) == 2 and type(x[0]) is int and type(x[1]) is str
            for x in answer.guards
        ),
        "malformed_sketch",
    )
    matches = [
        (opt, group)
        for opt, group in alternatives(world, tuple(scan(world)))
        if opt.choice == answer
    ]
    need(len(matches) == 1, "unverified_sketch")
    opt, group = matches[0]
    kind = (
        "open-template"
        if answer.producer is None
        else "open-consumer"
        if answer.consumer is None
        else "source-linked"
    )
    return Selection(kind, group, opt.gaps)
