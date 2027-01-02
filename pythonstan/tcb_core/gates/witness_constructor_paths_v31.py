"""Portable directions for terminal, conditional Python initializer uses.

catalog(world) derives proposals only from the current signed production files.
release(engine, directions) replays every requested proof on that engine.
None selects all independently verified uses. An empty sequence selects none.
The only possible output is an additive HeuristicSeed at the consumer site.
"""

from __future__ import annotations

import ast
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments
from pythonstan.tcb_core.gates.witness_constructor_flow_v31 import Flow
from pythonstan.tcb_core.gates.witness_constructor_provider_v31 import Providers
from pythonstan.tcb_core.gates.witness_constructor_shape_v31 import Shapes
from pythonstan.tcb_core.gates.witness_constructor_source_v31 import Index
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_family_v31 import _public, norm
from pythonstan.tcb_core.gates.witness_lexical_v31 import NESTED, permitted
from pythonstan.tcb_core.gates.witness_table_v31 import Event, var

_NAMES = ("runtime", "target", "member", "binding", "channel", "shape", "trace")


@dataclass(frozen=True, order=True, slots=True)
class Direction:
    scope: str
    span: tuple[int, int, int, int]
    runtime_class: str
    target: str
    member: str
    binding: str
    channel: str
    shape: str
    fingerprint: str

    @property
    def members(self):
        values = (
            self.runtime_class,
            self.target,
            self.member,
            self.binding,
            self.channel,
            self.shape,
            self.fingerprint,
        )
        return tuple(k + "=" + v for k, v in zip(_NAMES, values, strict=True))

    def record(self):
        return {"scope": self.scope, "span": list(self.span), "members": list(self.members)}

    @classmethod
    def parse(cls, row):
        if type(row) is not dict or row.keys() != {"scope", "span", "members"}:
            raise ValueError("record")
        scope, span, items = row["scope"], row["span"], row["members"]
        if type(scope) is not str or scope != norm(scope) or not permitted(scope, _public):
            raise ValueError("scope")
        if (
            type(span) not in (list, tuple)
            or len(span) != 4
            or not all(type(x) is int and 0 <= x <= 10**9 for x in span)
        ):
            raise ValueError("span")
        if span[0] == 0 or span[:2] >= span[2:]:
            raise ValueError("span")
        if type(items) not in (list, tuple) or len(items) != len(_NAMES):
            raise ValueError("members")
        vals = []
        for key, item in zip(_NAMES, items, strict=True):
            if type(item) is not str or len(item) > 512 or not item.startswith(key + "="):
                raise ValueError("member")
            vals.append(item[len(key) + 1 :])
        runtime, target, member, binding, channel, shape, trace = vals
        if not all(q == norm(q) and _public(q) for q in (runtime, target)):
            raise ValueError("class")
        if member != "__init__" or binding != "method" or not target.endswith(".__init__"):
            raise ValueError("initializer")
        if not channel.isidentifier() or not shape.isidentifier():
            raise ValueError("form")
        if len(trace) != 64 or set(trace) - set("0123456789abcdef"):
            raise ValueError("trace")
        return cls(scope, tuple(span), *vals)


@dataclass(frozen=True, slots=True)
class Offer:
    direction: Direction
    event: Event


class Catalog:
    def __init__(self, world):
        self.w = world
        self.i = Index(world)
        self.flow = Flow(self.i, Providers(self.i))
        self.files = {}
        self.count = self.i.stat

    def _file(self, u):
        module = u.module_qualname
        if module in self.files:
            return self.files[module]
        key = norm(module)
        units = self.i.mods
        if module not in units or self.i.chain.mods.get(key) != module:
            return
        package = module in self.w.lens.packages
        path = key.replace(".", "/") + ("/__init__.py" if package else ".py")
        actual = str(units[module].file_path).replace("\\", "/")
        if not ("/" + actual).endswith("/" + path):
            return
        tree = self.w.lens.modules[module]
        body = ast.dump(tree, annotate_fields=False, include_attributes=True)
        digest = sha256(body.encode()).hexdigest()
        self.files[module] = (path, digest)
        return self.files[module]

    def _scope(self, u):
        module = u.module_qualname
        if module in self.w.tainted or self.i.units.get(u.qualname) is not u:
            return False
        if self.w.units.get(u.scope_id) is not u or self.i.mods[module].file_path != u.file_path:
            return False
        ctx = self.w.ctx
        return ctx is None or (ctx.s._scopes.get(u.scope_id) is u and ctx.signed(u.qualname) is u)

    def _live(self, u, st):
        if not self._scope(u):
            return False
        if st.stmt_id in u.compiler_only_dispatch_ids or st.span.file_path != u.file_path:
            return False
        ctx = self.w.ctx
        if ctx is not None:
            pair = ctx.by_stmt.get(st.stmt_id)
            if not pair or pair[0] is not u or pair[1] is not st:
                return False
        return True

    def _steps(self, route, target, st):
        path = []
        for step in route.steps:
            for site in self.i.hops.get((step.site, step.symbol), ()):
                path.append(Step(site, "reexport", step.symbol))
            path.append(step)
        for base in self.i.chain.order(route.cls):
            if base not in self.w.classes:
                break
            original = self.w.definitions[base][1]
            for site in self.i.class_checks.get(base, ()):
                action = (
                    "conditional_registration" if site == original.stmt_id else "class_decorator"
                )
                path.append(Step(site, action, base))
            path.append(Step(original.stmt_id, "c3_class", base))
            if self.w.classes[base].scope_id == target.parent_scope_id:
                break
        direct = self.w.single(self.w.units[target.parent_scope_id], "__init__")
        path.extend(
            (
                Step(direct.stmt_id, "initializer_method", target.qualname),
                Step(st.stmt_id, "constructor_call", target.qualname),
            )
        )
        return tuple(path)

    def _offer(self, unit, call, node, route):
        nested = NESTED in unit.qualname
        if route.channel == "direct" and not nested and arguments(call) is not None:
            return
        dynamic = any(step.operation == "single_base_type" for step in route.steps)
        member = self.i.class_member(route.cls, factory=dynamic)
        if not member:
            self.count["invalid_member"] += 1
            return
        shape = Shapes(self.i, unit, route.inputs).feasible(member, call, node, route.partial)
        if not shape:
            self.count["binding_rejected"] += 1
            return
        target = member.scope
        path = self._steps(route, target, call)
        stable = []
        for step in path:
            pair = self.w.layout.get(step.site)
            if not pair or not self._live(*pair):
                return
            current, op = pair
            file = self._file(current)
            if not file:
                return
            stable.append(
                (
                    step.operation,
                    norm(step.symbol),
                    norm(current.qualname),
                    type(op).__name__,
                    _span(op),
                    file,
                )
            )
        if not self._live(unit, call) or self.w.layout[call.stmt_id][1] is not call:
            return
        if not self._scope(target) or not self._scope(self.w.classes[route.cls]):
            return
        channel = ("nested_" if nested else "") + route.channel
        fields = (
            norm(unit.qualname),
            _span(call),
            norm(route.cls),
            norm(target.qualname),
            "__init__",
            member.binding,
            channel,
            shape,
        )
        raw = json.dumps(
            ("initializer/v1", fields, stable), separators=(",", ":"), ensure_ascii=True
        )
        spec = Direction(*fields, sha256(raw.encode()).hexdigest())
        event = Event(
            call.stmt_id,
            unit.scope_id,
            target.scope_id,
            "constructor_" + channel,
            Receiver(route.cls, None),
            Origin(None, None, None, path),
        )
        return Offer(spec, event)

    def offers(self):
        for u, st, node in self.i.calls:
            offers = {}
            for route in self.flow.resolve(u, node.func):
                if offer := self._offer(u, st, node, route):
                    offers[offer.direction] = offer
                if len(offers) > 32:
                    break
            if len(offers) > 32:
                self.count["width_refused"] += 1
                continue
            yield from offers.values()


def catalog(world):
    """Serialize only the address. The event always belongs to the current build."""
    return tuple(sorted({x.direction for x in Catalog(world).offers()}))


def _selection(directions):
    if directions is None:
        return None
    result = set()
    for i, d in enumerate(directions):
        if i >= 4096 or type(d) is not Direction or type(d.span) is not tuple:
            raise ValueError("selection")
        if Direction.parse(d.record()) != d:
            raise ValueError("spelling")
        result.add(d)
    return result


def _admit(engine, event, native):
    table, facts = engine.table, engine.ev
    host, call = engine.world.layout[event.site]
    target = engine.world.units[event.target]
    if event.site in facts.closed or (event.site, target.qualname) in facts.exact:
        return False
    if (event.site, event.target) in table.events:
        return False
    if host.module_qualname in facts.polluted or target.module_qualname in facts.polluted:
        return False
    if any(
        engine.world.layout[x.site][0].module_qualname in facts.polluted for x in event.proof.path
    ):
        return False
    if not isinstance(call, ir.IRCallStmt) or event.site in host.compiler_only_dispatch_ids:
        return False
    place = var(host.scope_id, call.func_var)
    if place in facts.blocked:
        return False
    active = native.get(event.site, ())
    return event.receiver.cls in active or (not active and place not in facts.known)


def release(engine, directions=None):
    """Verify the requested slice afresh. Never enqueue a receiver or a transfer."""
    start = process_time_ns()
    world = engine.world
    table = engine.table
    count = Counter()
    if table.stop:
        return count
    try:
        requested = _selection(directions)
    except (TypeError, ValueError, AttributeError):
        count["malformed"] += 1
        return count
    if requested is not None and not requested:
        return count
    if requested is not None:
        count["requested"] = len(requested)
    solver = world.ctx.s if world.ctx is not None else None
    revision = solver.settled_publication() if solver is not None else None
    if solver is not None and (revision is None or solver._budget_exhausted):
        return count
    native = defaultdict(set)
    for site, q in engine.ev.exact:
        if q in world.classes:
            native[site].add(q)
    verifier = Catalog(world)
    pending = {}
    for row in verifier.offers():
        if requested is not None and row.direction not in requested:
            continue
        count["matched"] += 1
        event = row.event
        if not _admit(engine, event, native):
            count["unavailable"] += 1
            continue
        key = event.site, event.target
        if key not in pending or row.direction < pending[key].direction:
            pending[key] = row
    count.update(verifier.count)
    if requested is not None:
        count["unmatched"] = len(requested) - count["matched"]
    if table.stop or (
        solver is not None
        and (solver._budget_exhausted or solver.settled_publication() is not revision)
    ):
        count["cancelled"] += 1
        return count
    for key, offer in pending.items():
        if key not in table.events:
            table.events[key] = offer.event
            count["added"] += 1
            count["via_" + offer.direction.channel] += 1
    count["cpu_ns"] = process_time_ns() - start
    table.count.update({"constructor_path_" + k: v for k, v in count.items()})
    return count
