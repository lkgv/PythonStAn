"""Conditional direct function uses through a class alias or a generator.

The public question supplies an address. Declaration, copy or capture,
consumer, lookup and ordinary argument binding are reconstructed from the
current signed world. A successful check creates one conditional call only.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates import (
    witness_binding_v31 as binding,
    witness_family_v31 as family,
    witness_lexical_v31 as lex,
)
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, numbers, require
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step, roots
from pythonstan.tcb_core.gates.witness_routes_v31 import Direction
from pythonstan.tcb_core.gates.witness_table_v31 import Event
from pythonstan.tcb_core.gates.witness_world_v31 import Member
from pythonstan.tcb_core.lattice import intern_table as ids

CONSUMERS = frozenset(
    ("list", "dict", "tuple", "set", "frozenset", "sorted", "all", "any", "min", "max", "sum")
)


@dataclass(frozen=True, slots=True)
class Use:
    unit: object
    owner: object
    declaration: object
    target: object
    call: object
    operation: str
    name: str
    raw: str
    steps: tuple
    source: str

    def identify(self, w):
        steps = []
        for st in self.steps:
            u, op = w.layout[st.site]
            steps.append(
                [norm(u.qualname), type(op).__name__, _span(op), st.operation, norm(st.symbol)]
            )
        encoded = dumps(
            [self.operation, self.name, self.raw, self.source, steps], separators=(",", ":")
        ).encode()
        return Direction(
            norm(self.unit.qualname),
            _span(self.call),
            norm(self.target.qualname),
            "reference",
            sha256(encoded).hexdigest(),
        ), steps


def single(items):
    items = tuple(items)
    return items[0] if len(items) == 1 else None


def symbol(u):
    return lex.permitted(u.qualname, family._public)


def at_call(u, node):
    return single(
        s
        for s in u.stmts
        if isinstance(s, ir.IRCallStmt)
        and _span(s) == _span(node)
        and s.stmt_id not in u.compiler_only_dispatch_ids
        and s.generator_body is None
    )


def evaluated(node):
    """A comprehension evaluates only its outer iterable in this frame."""
    for item in lex._contents(node):
        yield item
        if (
            isinstance(item, (ast.GeneratorExp, ast.ListComp, ast.DictComp, ast.SetComp))
            and item.generators
        ):
            source = item.generators[0].iter
            if isinstance(source, ast.Call):
                yield source


def supported(expr, st):
    return (
        st is not None
        and len(expr.args) == len(st.pos_args)
        and not any(isinstance(a, ast.Starred) for a in expr.args)
        and tuple(x.arg for x in expr.keywords) == tuple(k for k, _ in st.kw_args)
        and binding.arguments(st) is not None
    )


class Scanner:
    def __init__(self, w):
        self.w = w
        self.count = Counter()
        self.digests = {}
        self.stores = defaultdict(set)
        for unit in w.units.values():
            if (
                unit.parent_scope_id in w.units
                and w.units[unit.parent_scope_id].kind is ir.ScopeKind.CLASS
            ):
                self.stores[unit.parent_scope_id].update(
                    op.attr_name for op in unit.stmts if isinstance(op, ir.IRStoreAttr)
                )
        self.lex = lex.Bodies(w, roots(w.units, (), (), None, (), (), w.tainted), family._public)

    def stamp(self, u):
        key = u.module_qualname
        if key not in self.digests:
            payload = ast.dump(self.w.lens.modules[key], include_attributes=True).encode()
            self.digests[key] = sha256(payload).hexdigest()
        return self.digests[key]

    def definition(self, holder, node, name, call, *, bound):
        st = self.w.single(holder, name)
        if (
            not isinstance(st, ir.IRFuncDef)
            or st.is_async
            or st.decorator_vars
            or st.stmt_id in holder.compiler_only_dispatch_ids
        ):
            return
        target = self.w.units.get(st.child_scope_id)
        if not target or target.kind is not ir.ScopeKind.FUNCTION or not symbol(target):
            return
        if (
            target.parent_scope_id != holder.scope_id
            or target.file_path != holder.file_path
            or target.module_qualname != holder.module_qualname
        ):
            return
        sep = lex.NESTED if holder.kind is ir.ScopeKind.FUNCTION else "."
        if (
            target.qualname != holder.qualname + sep + name
            or len(self.w.keys[target.qualname]) != 1
        ):
            return
        src = self.lex.get(target)
        if (
            not isinstance(src, ast.FunctionDef)
            or src.name != name
            or src.decorator_list
            or src not in node.body
            or _span(src) != _span(st)
        ):
            return
        if not binding.bind(
            Member(target, "method" if bound else "function", False),
            call,
            None,
            binding.arguments(call),
            bound=bound,
        ):
            return
        return st, target

    def aliases(self, u, focus):
        w = self.w
        owner = w.units.get(u.parent_scope_id)
        if owner is None or owner.kind is not ir.ScopeKind.CLASS or owner.qualname not in w.classes:
            return
        if not w.lineage_ok(owner.qualname) or not any(
            isinstance(s, ir.IRCopyVar) for s in owner.stmts
        ):
            return
        physical = family._host(w, u)
        if not physical:
            return
        raw, cls, _ = physical
        node = w.lens.classes[cls]
        src = self.lex.get(u)
        if not isinstance(src, ast.FunctionDef) or src.decorator_list or src not in node.body:
            return
        for expr in evaluated(src):
            if not isinstance(expr, ast.Call) or not isinstance(expr.func, ast.Attribute):
                continue
            if not isinstance(expr.func.value, ast.Name) or expr.func.value.id != raw:
                continue
            if focus is not None and (norm(u.qualname), _span(expr)) not in focus:
                continue
            row = self.class_use(u, owner, expr, raw)
            if row is not None:
                yield row

    def lookup(self, u, node, expr, raw):
        w = self.w
        selector = expr.func.attr
        if selector.startswith("__"):
            return
        alias = single(
            n
            for n in node.body
            if isinstance(n, ast.Assign)
            and isinstance(n.value, ast.Name)
            and all(isinstance(k, ast.Name) for k in n.targets)
            and sum(k.id == selector for k in n.targets) == 1
        )
        if alias is None:
            return
        orig = alias.value.id
        if orig == selector or orig.startswith("__"):
            return
        call = at_call(u, expr)
        if not supported(expr, call):
            return
        load = w.single(u, call.func_var)
        if (
            not isinstance(load, ir.IRLoadAttr)
            or load.base_var != raw
            or load.attr_name != selector
        ):
            return
        if (
            _span(load) != _span(expr.func)
            or not precedes(u, load, call)
            or load.stmt_id in u.compiler_only_dispatch_ids
        ):
            return
        return selector, orig, call, load, alias

    def copies(self, owner, selector, orig, alias):
        w = self.w
        copies = []
        key = selector
        for _ in range(3):
            op = w.single(owner, key)
            if not isinstance(op, ir.IRCopyVar) or op.stmt_id in owner.compiler_only_dispatch_ids:
                break
            if copies and not precedes(owner, op, copies[-1]):
                break
            copies.append(op)
            key = op.source
            if key == orig:
                break
            if not key.startswith("$"):
                break
        if not copies or key != orig:
            return
        a, b, c, d = _span(alias)
        for op in copies:
            i, j, k, end_col = _span(op)
            if (i, j) < (a, b) or (k, end_col) > (c, d):
                return
        return copies

    def class_use(self, u, owner, expr, raw):
        w = self.w
        cls = owner.qualname
        node = w.lens.classes[cls]
        row = self.lookup(u, node, expr, raw)
        if not row:
            return
        selector, orig, call, load, alias = row
        copies = self.copies(owner, selector, orig, alias)
        if not copies:
            return
        record = self.definition(owner, node, orig, call, bound=True)
        if not record:
            return
        declaration, target = record
        if not precedes(owner, declaration, copies[-1]) or target is u:
            return
        member = w.member(cls, orig)
        if not member or member.scope is not target or member.guarded or member.binding != "method":
            return
        labels = (selector, orig, "__getattribute__")
        if any(
            w.binding.get((w.classes[q].scope_id, "__getattribute__"))
            for q in w.order(cls)
            if q in w.classes
        ):
            return
        if self.stores[owner.scope_id].intersection(labels):
            return
        steps = (
            Step(declaration.stmt_id, "define", target.qualname),
            *(Step(st.stmt_id, "class_alias", selector) for st in reversed(copies)),
            Step(load.stmt_id, "lookup", cls),
            Step(call.stmt_id, "bind", target.qualname),
        )
        return Use(u, owner, owner, target, call, "alias", orig, raw, steps, self.stamp(u))

    def invocation(self, u, focus):
        w = self.w
        if (
            not u.is_comprehension
            or u.eager_call_owner is not None
            or not u.qualname.endswith(lex.NESTED + "<genexpr>")
        ):
            return
        gen = self.lex.get(u)
        if not isinstance(gen, ast.GeneratorExp) or len(gen.generators) != 1:
            return
        clause = gen.generators[0]
        if clause.is_async or clause.ifs or not isinstance(clause.target, ast.Name):
            return
        if isinstance(clause.iter, (ast.Tuple, ast.List, ast.Set)) and not clause.iter.elts:
            return
        expr = gen.elt
        if not isinstance(expr, ast.Call) or not isinstance(expr.func, ast.Name):
            return
        if focus is not None and (norm(u.qualname), _span(expr)) not in focus:
            return
        name = expr.func.id
        if name == clause.target.id or name in u.local_vars or w.binding.get((u.scope_id, name)):
            return
        call = at_call(u, expr)
        if not supported(expr, call) or call.func_var != name:
            return
        return gen, name, call

    def sink(self, u, gen, name):
        w = self.w
        root = w.units.get(u.parent_scope_id)
        if root is None or root.kind is not ir.ScopeKind.FUNCTION:
            return
        src = self.lex.get(root)
        module = single(w.keys.get(u.module_qualname, ()))
        if (
            not isinstance(src, ast.FunctionDef)
            or not module
            or module.kind is not ir.ScopeKind.MODULE
        ):
            return
        feed = single(
            c
            for c in lex._contents(src)
            if isinstance(c, ast.Call)
            and c.args == [gen]
            and not c.keywords
            and isinstance(c.func, ast.Name)
            and c.func.id in CONSUMERS
        )
        if feed is None:
            return
        builtin = feed.func.id
        if builtin not in root.global_vars or w.binding.get((module.scope_id, builtin)):
            return
        if any(
            (isinstance(n, (ast.Global, ast.Nonlocal)) and {name, builtin}.intersection(n.names))
            or (isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names))
            for n in ast.walk(w.lens.modules[u.module_qualname])
        ):
            return
        return root, src, module, feed

    def generator_flow(self, u, root, feed, call):
        w = self.w
        builtin = feed.func.id
        consumer = at_call(root, feed)
        entry = self.lex.entries.get(u.scope_id)
        if (
            not isinstance(entry, ir.IRCallStmt)
            or entry.generator_body != u.scope_id
            or not supported(feed, consumer)
        ):
            return
        if (
            consumer.func_var != builtin
            or consumer.pos_args != ((entry.target, False),)
            or not precedes(root, entry, consumer)
        ):
            return
        if w.single(root, entry.target) is not entry:
            return
        capture = w.single(root, entry.pos_args[0][0])
        if (
            not isinstance(capture, ops.IRUnaryOp)
            or capture.op.name != "ITER_INIT"
            or not precedes(root, capture, entry)
        ):
            return
        nxt = single(
            s for s in u.stmts if isinstance(s, ops.IRUnaryOp) and s.op.name == "ITER_NEXT"
        )
        if not nxt or not precedes(u, nxt, call):
            return
        return capture, entry, consumer, nxt

    def generators(self, u, focus):
        w = self.w
        action = self.invocation(u, focus)
        if not action:
            return
        gen, name, call = action
        sink = self.sink(u, gen, name)
        if not sink:
            return
        root, src, module, feed = sink
        builtin = feed.func.id
        flow = self.generator_flow(u, root, feed, call)
        if not flow:
            return
        capture, entry, consumer, nxt = flow
        if name in dict(u.free_bindings):
            if self.lex.source_owner(u, name) is not root:
                return
            holder, body, op = root, src, "cell"
        elif name in u.global_vars:
            holder, body, op = module, w.lens.modules[u.module_qualname], "global"
        else:
            return
        record = self.definition(holder, body, name, call, bound=False)
        if not record:
            return
        definition, target = record
        if target is root or (holder is root and not precedes(root, definition, entry)):
            return
        steps = (
            Step(definition.stmt_id, "define", target.qualname),
            Step(capture.stmt_id, "iterator", root.qualname),
            Step(entry.stmt_id, "generator", u.qualname),
            Step(consumer.stmt_id, "consume", "builtins." + builtin),
            Step(nxt.stmt_id, "advance", u.qualname),
            Step(call.stmt_id, "bind", target.qualname),
        )
        yield Use(u, root, holder, target, call, op, name, builtin, steps, self.stamp(u))

    def scan(self, focus=None):
        hosts = {key for key, _ in focus} if focus is not None else None
        for u in self.w.units.values():
            if u.kind is not ir.ScopeKind.FUNCTION or u.module_qualname in self.w.tainted:
                continue
            if hosts is not None and norm(u.qualname) not in hosts:
                continue
            if not symbol(u) or len(self.w.keys[u.qualname]) != 1:
                continue
            generate = self.generators if u.is_comprehension else self.aliases
            for row in generate(u, focus):
                self.count[row.operation] += 1
                yield row


class Current:
    """Read existing private slots only. Never create a solver object or join peers."""

    def __init__(self, ctx):
        require(ctx is not None, "context")
        self.ctx = ctx
        self.s = ctx.s
        self.blocks = self.s._builtin_blocks

    def declared(self, u):
        return self.ctx.signed(u.qualname) is u

    def signed(self, u):
        frames = self.s._frames
        return (
            self.declared(u)
            and u.scope_id not in frames.active
            and u.scope_id not in frames.external
            and (u.scope_id not in frames.scopes or u.scope_id in frames.clean)
        )

    def value(self, desc):
        slot = self.s._intern._slot_map.get(desc)
        if slot is None:
            return (), False
        require(self.s._frames.public_peer(slot) is None, "split")
        value = self.s._slot(slot)
        require(not value.v_heur, "mixed")
        return tuple(value.v_exact), bool(value.omega_open)

    def atom(self, key):
        return self.s._intern.get_atom(key)

    def bad(self, u, op):
        state = self.s._call_evidence.get((u.scope_id, op.stmt_id))
        return bool(state and state.binding_errors)


def closed(read, desc):
    pos, opened = read.value(desc)
    require(len(pos) == 1 and not opened, "identity")
    return pos[0]


def support(w, ev, x, read):
    # The target contributes only the identity and signature of its signed
    # declaration. Its body, formals, frame, and returns supply no evidence.
    require(read.declared(x.target) and x.target.module_qualname not in ev.polluted, "target")
    units = (x.unit, x.owner, x.declaration)
    require(all(read.signed(u) and u.module_qualname not in ev.polluted for u in units), "foreign")
    site = x.call.stmt_id
    require(site not in ev.closed and not read.bad(x.unit, x.call), "site")
    require(w.layout[site][0] is x.unit and w.layout[site][1] is x.call, "layout")
    if x.operation == "cell":
        owner = dict(x.declaration.cell_bindings).get(x.name)
        require(owner is not None and owner == dict(x.unit.free_bindings).get(x.name), "capture")
        source = ids.SlotDescriptor(ids.SlotKind.CELL, owner, "")
    else:
        source = ids.make_var_slot_desc(x.declaration.scope_id, x.name)
    token = closed(read, source)
    symbol = read.atom(token)
    require(
        symbol.kind is ids.AtomKind.FUNCTION and symbol.qualname == x.target.qualname, "function"
    )
    if x.operation == "alias":
        for copy in x.steps[1:-2]:
            u, op = w.layout[copy.site]
            require(u is x.declaration and isinstance(op, ir.IRCopyVar), "copy")
            require(closed(read, ids.make_var_slot_desc(u.scope_id, op.target)) == token, "rebound")
        self_ids, _ = read.value(ids.SlotDescriptor(ids.SlotKind.PARAM, x.unit.scope_id, x.raw))
        require(0 < len(self_ids) <= 32, "receiver")
        selector = w.layout[x.steps[-2].site][1].attr_name
        for ident in self_ids:
            atom = read.atom(ident)
            require(
                atom.kind is ids.AtomKind.INSTANCE and atom.class_qualname == x.owner.qualname,
                "class",
            )
            values, _ = read.value(ids.make_field_slot_desc(ident, selector))
            require(not values, "shadow")
        for desc in (
            ids.make_call_target_slot_desc(site),
            ids.make_var_slot_desc(x.unit.scope_id, x.call.func_var),
        ):
            bound, _ = read.value(desc)
            require(not bound, "resolved")
        return "alias"
    require(closed(read, ids.make_call_target_slot_desc(site)) == token, "operand")
    u, gen = w.layout[x.steps[2].site]
    require(
        u is x.owner and gen.generator_body == x.unit.scope_id and not read.bad(u, gen), "generator"
    )
    created, _ = read.value(ids.make_var_slot_desc(u.scope_id, gen.target))
    require(len(created) == 1, "creation")
    value = read.atom(created[0])
    require(value.kind is ids.AtomKind.GENERATOR and value.alloc_stmt_id == gen.stmt_id, "identity")
    _, consumer = w.layout[x.steps[3].site]
    require(not read.bad(u, consumer), "consumer")
    mod = u.module_qualname
    require(read.blocks.isdisjoint(((mod, "*"), (mod, x.raw), ("*", x.raw))), "builtin")
    # An absent builtin anchor is common for opaque primitive lowering.
    # In that case the consumer is a lexical condition, never a receipt.
    q = "builtins." + x.raw
    anchored, opened = read.value(ids.make_call_target_slot_desc(consumer.stmt_id))
    if anchored:
        require(len(anchored) == 1 and not opened, "consumer_target")
        primitive = read.atom(anchored[0])
        require(
            primitive.kind in (ids.AtomKind.BUILTIN_FUNC, ids.AtomKind.CLASS)
            and primitive.qualname == q,
            "consumer_target",
        )
    if consumer.stmt_id in ev.closed:
        require((consumer.stmt_id, q) in ev.exact, "closed_consumer")
    return "builtin" if anchored else "lexical"


def parse(q):
    require(len(q.members) == 3 and q.members[0] == "path=reference", "channel")
    _, name, trace = q.members
    require(
        name.startswith("target=")
        and lex.permitted(name[7:], family._public)
        and lex.permitted(q.scope, family._public),
        "symbol",
    )
    require(
        len(trace) == 70
        and trace.startswith("trace=")
        and set(trace[6:]) <= set("0123456789abcdef"),
        "digest",
    )
    d = Direction(q.scope, numbers(q.subject), name[7:], "reference", trace[6:])
    require(d.query() == q, "encoding")
    return d


def admit(engine, index, x, count):
    require(x is not None, "missing")
    site = x.call.stmt_id
    key = (site, x.target.scope_id)
    if key in engine.table.events or (site, x.target.qualname) in engine.ev.exact:
        return "covered"
    route = support(engine.world, engine.ev, x, Current(engine.world.ctx))
    recipient = (
        Receiver(x.owner.qualname, None)
        if x.operation == "alias"
        else Receiver(x.target.qualname, None, "function")
    )
    engine.table.events[key] = Event(
        site,
        x.unit.scope_id,
        x.target.scope_id,
        "producer_reference",
        recipient,
        Origin(None, None, index, x.steps),
    )
    count["reference_support_" + route] += 1
    return "accepted"


def release(engine, pairs, count):
    start = process_time_ns()
    tasks = defaultdict(list)
    for i, q in pairs:
        try:
            tasks[parse(q)].append(i)
        except Refused as exc:
            count["producer_refused"] += 1
            count["reference_reject_" + str(exc)] += 1
    dup = sum(len(ids_) for ids_ in tasks.values() if len(ids_) > 1)
    count["reference_duplicates"] += dup
    count["producer_refused"] += dup
    requests = {k: v[0] for k, v in tasks.items() if len(v) == 1}
    if requests:
        # Match directly against the complete current world. Production-only
        # proposals can neither introduce a declaration nor hide a collision.
        world = engine.world
        scan = Scanner(world)
        rows = defaultdict(list)
        for x in scan.scan({(d.host, d.span) for d in requests}):
            d, _ = x.identify(world)
            if d in requests:
                rows[d].append(x)
        count.update({"reference_scan_" + k: v for k, v in scan.count.items()})
        for d, i in requests.items():
            try:
                outcome = admit(engine, i, single(rows[d]), count)
            except Refused as exc:
                count["reference_reject_" + str(exc)] += 1
                outcome = "refused"
            count["producer_" + outcome] += 1
            count["reference_" + outcome] += 1
    count["reference_cpu_ns"] += process_time_ns() - start
