"""Revision-local admission checks for existing positive witness paths.

A positive instance atom is evidence of a possible allocation. It does not
establish that its caller ran, that a field survived until use, or that a
synthetic entry is a real invocation. Recheck those obligations here. An
uncertain check removes authority only, and never closes any solver port.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict, deque
from dataclasses import replace

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import interference_v31 as checks
from pythonstan.tcb_core.gates import operator_support_v31 as support
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.property_families_v31 import existing_slot
from pythonstan.tcb_core.gates.recent_object_v31 import Refused as Interference
from pythonstan.tcb_core.gates.registry_guard_v31 import Refused, require, single
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_world_v31 import Member
from pythonstan.tcb_core.lattice import intern_table as ids


def limited(event):
    """Keep the structural steps while removing unsupported physical identities."""
    proof = replace(event.proof, anchor=None, allocation=None)
    return replace(event, proof=proof, receiver=event.receiver.limited())


def _dead(tree):
    for n in ast.walk(tree):
        if isinstance(n, (ast.If, ast.While, ast.IfExp)) and isinstance(n.test, ast.Constant):
            if isinstance(n, ast.IfExp):
                yield n.orelse if n.test.value else n.body
            elif not n.test.value:
                yield from n.body
            elif isinstance(n, ast.If):
                yield from n.orelse
        if isinstance(n, ast.BoolOp):
            for i, v in enumerate(n.values):
                if isinstance(v, ast.Constant) and bool(v.value) == isinstance(n.op, ast.Or):
                    yield from n.values[i + 1 :]
                    break
        for key in ("body", "orelse", "finalbody"):
            block = getattr(n, key, None)
            if not isinstance(block, list):
                continue
            for i, stmt in enumerate(block):
                if isinstance(stmt, (ast.Return, ast.Raise, ast.Break, ast.Continue)):
                    yield from block[i + 1 :]
                    break


class Authority:
    """Use only inside one immutable publication, never across DRed or replay."""

    def __init__(self, w, facts, reader=None):
        self.w = w
        self.ev = facts
        self.ctx = getattr(w, "ctx", None)
        self.reader = reader
        self.impossible = {}
        self.checked = {}
        self.revision = self.ctx.s.settled_publication() if self.ctx else None
        self.proved = set()
        self.pending = set()
        self.global_writes = {(w.units[uid].module_qualname, name) for (uid, name), rows in w.binding.items()
                              if rows and w.units[uid].kind is not ir.ScopeKind.MODULE
                              and name in w.units[uid].global_vars}
        self.incoming = defaultdict(list)
        for site, name in facts.exact:
            if site in w.layout:
                self.incoming[name].append(site)

    @property
    def raw(self):
        if self.reader is None:
            self.reader = support.Reader(self.ctx, Counter())
        return self.reader

    def current(self):
        return (self.ctx is not None and self.revision is not None
                and self.ctx.s.settled_publication() is self.revision
                and not self.ctx.s._budget_exhausted)

    def _prove(self, key, check, *args):
        if not self.current() or key in self.pending or len(self.pending) >= 48:
            return False
        if key in self.proved:
            return True
        self.pending.add(key)
        try:
            if check(*args):
                self.proved.add(key)
                return True
        except (Refused, Interference):
            pass
        finally:
            self.pending.remove(key)
        return False

    def live(self, unit, st):
        mod = unit.module_qualname
        if (not self.current() or mod in self.ev.polluted or unit.scope_id in self.ev.visited
                or self.ctx.signed(unit.qualname) is not unit
                or st.stmt_id in unit.compiler_only_dispatch_ids
                or mod not in self.w.lens.modules):
            return False
        if mod not in self.impossible:
            self.impossible[mod] = tuple(_span(x) for x in _dead(self.w.lens.modules[mod]))
        pos = _span(st)[:2]
        return not any(row[:2] <= pos < row[2:] for row in self.impossible[mod])

    def _check(self, cls, label, field):
        key = cls, label, field
        if not self.current():
            return None
        if key not in self.checked:
            watch = {}
            result = None
            try:
                order = checks.order(self.ctx, cls, watch)
                if order == self.w.order(cls):
                    if field:
                        result = checks.field(self.ctx, order, label, watch)
                    else:
                        checks.member(self.ctx, order, label, watch)
                        result = True
            except Interference:
                pass
            self.checked[key] = None if any(v.v_heur for v in watch.values()) else result
        return self.checked[key]

    def member(self, cls, label):
        """Signed C3 and strict interference for a separately selected member."""
        return self._check(cls, label, False) is True

    def _slot(self, unit, raw):
        return self.raw.read(existing_slot(self.ctx, unit, raw))

    def _after(self, host, module, writer):
        """One physical ingress after a module binding, visiting each caller once."""
        if host.kind is ir.ScopeKind.CLASS:
            entry = self.w.definitions.get(host.qualname)
            return bool(entry and entry[0] is module and writer < entry[1].stmt_id)
        seen = {host.scope_id}
        todo = deque([(host, 0)])
        while todo:
            target, depth = todo.popleft()
            if depth >= 24:
                continue
            for site in self.incoming.get(target.qualname, ()):
                caller, _ = self.w.layout[site]
                if caller.scope_id in seen or caller.module_qualname != module.qualname:
                    continue
                if caller is module and site <= writer:
                    continue
                if self.entered(target, site=site):
                    if caller is module:
                        return True
                    seen.add(caller.scope_id)
                    todo.append((caller, depth + 1))
        return False

    def _writer(self, unit, raw, before, token):
        """Trace one physical operand through ordered, single-assignment copies."""
        for _ in range(24):
            require(token in self._slot(unit, raw).positives, "operand_token")
            owner = self.ctx.module[unit.module_qualname] if raw in unit.global_vars else unit
            if owner.kind is ir.ScopeKind.MODULE:
                require((owner.qualname, raw) not in self.global_writes, "global_replacement")
            rows = self.w.binding.get((owner.scope_id, raw), ())
            if not rows and owner is unit and unit.param_sig is not None:
                require(raw in self.ctx.s._parameters(unit.param_sig), "unbound")
                return unit, None, raw
            writer = single(rows, "reaching_writer")
            require(self.live(owner, writer), "dead_writer")
            if owner is unit:
                require(writer.stmt_id < before.stmt_id, "read_before_write")
            else:
                require(self._after(unit, owner, writer.stmt_id), "early_global")
            if not isinstance(writer, ir.IRCopyVar):
                return owner, writer, raw
            require(not writer.may_read_unbound, "copy")
            unit, raw, before = owner, writer.source, writer
        raise Refused("copy_limit")

    def _load(self, unit, st):
        row = single(self.raw.loads.get(st.stmt_id, ()), "load")
        frames = self.ctx.s._frames
        require(row.scope_id == unit.scope_id and not row.provenance_bit and not row.synthetic_entry
                and frames.live(row) and not frames.conditional(row), "load_route")
        require(row.member_name == st.attr_name and row.src_slot == self._slot(unit, st.base_var).slot,
                "load_receiver")
        anchor = self.raw.cell(ids.make_anchor_slot_desc(st.stmt_id))
        require(row.dst_slot == row.anchor_slot == anchor.slot, "load_anchor")
        return anchor

    def receiver_load(self, unit, load, token):
        """The physical load must consume precisely this supported receiver."""
        if not isinstance(load, ir.IRLoadAttr) or not self.reaches(unit, load.base_var, load, token):
            return False
        try:
            self._load(unit, load)
            return True
        except (Interference, Refused):
            return False

    def _symbol(self, owner, producer, atom):
        if self.ctx.signed(atom.qualname) is None:
            return False
        if isinstance(producer, (ir.IRClassDef, ir.IRFuncDef)):
            return self.ctx.signed(atom.qualname) is self.w.units.get(producer.child_scope_id)
        if isinstance(producer, ir.IRImportStmt):
            if not producer.imported_symbol or producer.imported_symbol == "*":
                return False
            alias = producer.target_var
            mod = owner.module_qualname
            if self.w.lens.imports.get(mod, {}).get(alias) == atom.qualname:
                return True
            if atom.kind is ids.AtomKind.CLASS:
                from pythonstan.tcb_core.gates.demand_names_v31 import resolve
                return resolve(self.ctx, mod, ast.Name(id=alias), {}) == atom.qualname
            return False
        if not isinstance(producer, ir.IRLoadAttr):
            return False
        module, _, symbol = atom.qualname.rpartition(".")
        if symbol != producer.attr_name:
            return False
        for token in self._slot(owner, producer.base_var).positives:
            value = self.ctx.slots.get_atom(token)
            if value.kind is ids.AtomKind.MODULE and value.qualname == module:
                _, imp, _ = self._writer(owner, producer.base_var, producer, token)
                return isinstance(imp, ir.IRImportStmt)
        return False

    def reaches(self, unit, raw_name, before_stmt, atom_id):
        """True only for a supported operand reaching this signed IR use.

        This is a positive check within one settled publication. False means
        conditional, never evidence against another target or proof of closure.
        """
        site = getattr(before_stmt, "stmt_id", None)
        if atom_id is None or site is None or self.w.layout.get(site, (None, None))[1] is not before_stmt:
            return False
        if self.w.layout[site][0] is not unit or not self.live(unit, before_stmt):
            return False
        key = "reach", unit.scope_id, raw_name, before_stmt.stmt_id, atom_id
        return self._prove(key, self._reaches, unit, raw_name, before_stmt, atom_id)

    def _reaches(self, unit, raw, before, token):
        if not self.entered(unit):
            return False
        owner, origin, label = self._writer(unit, raw, before, token)
        atom = self.ctx.slots.get_atom(token)
        if atom.kind in (ids.AtomKind.CLASS, ids.AtomKind.FUNCTION):
            return self._symbol(owner, origin, atom)
        if atom.kind is ids.AtomKind.BOUND_METHOD:
            if not isinstance(origin, ir.IRLoadAttr) or atom.receiver_atom is None:
                return False
            receiver = self.ctx.slots.get_atom(atom.receiver_atom)
            if receiver.kind is not ids.AtomKind.INSTANCE:
                return False
            cls, name = receiver.class_qualname, origin.attr_name
            actual = self.w.member(cls, name)
            return bool(actual and not actual.guarded and actual.scope.qualname == atom.qualname
                        and self.member(cls, name) and self.w.confirmed_method(cls, name, actual)
                        and token in self._load(owner, origin).positives
                        and self.reaches(owner, origin.base_var, origin, atom.receiver_atom))
        if atom.kind is not ids.AtomKind.INSTANCE:
            return False
        cls, site = atom.class_qualname, atom.alloc_stmt_id
        if not self.allocation(site, token, cls):
            return False
        if origin is None:
            return self.root(("v", owner.scope_id, label), self._slot(owner, label).slot, token, cls, site)
        if isinstance(origin, ir.IRLoadAttr):
            for index in self._slot(owner, origin.base_var).positives:
                base = self.ctx.slots.get_atom(index)
                if base.kind is not ids.AtomKind.INSTANCE:
                    continue
                if self.reaches(owner, origin.base_var, origin, index):
                    allowed = self.field(base.class_qualname, origin.attr_name, index, at=origin)
                    if allowed and token in allowed:
                        return True
            return False
        return isinstance(origin, ir.IRCallStmt) and origin.stmt_id == site

    def values(self, unit, raw, before):
        """Return only real instance operands eligible for argument or store transfer."""
        if not self.current():
            return frozenset()
        try:
            row = self._slot(unit, raw)
        except (Refused, Interference):
            return frozenset()
        return frozenset(i for i in row.positives
                         if self.ctx.slots.get_atom(i).kind is ids.AtomKind.INSTANCE
                         and self.reaches(unit, raw, before, i))

    def _packet(self, site, target, pinned=None):
        """Require a live, ordinary call with its own physical operands."""
        unit, st = self.w.layout[site]
        require(isinstance(st, ir.IRCallStmt) and self.live(unit, st), "caller")
        require(st.generator_body is None and not st.subscript_delete, "synthetic")
        require((site, target) in self.ev.exact and self.raw.supported(site, target), "edge")
        args = arguments(st)
        require(args is not None, "packs")
        call = self.raw.actual(unit, site)
        source = self.raw.cell(ids.make_call_target_slot_desc(site))
        require(source.slot == call.src, "call_target")
        def operand(v):
            if pinned and v == pinned[0]:
                return self.raw.read(pinned[1]).slot
            return self._slot(unit, v).slot

        pos = tuple((operand(v), False) for v in args[0])
        kw = tuple((k, operand(v)) for k, v in args[1])
        require((call.pos, call.kw) == (pos, kw), "operands")
        if call.dst is not None or st.target:
            require(self.raw.cell(ids.make_anchor_slot_desc(site)).slot == call.dst, "anchor")
        return unit, st, source, call.dst

    def registered(self, site, registrar, raw, slot):
        # The registry proof supplies the real pre-decoration slot. A decorator
        # consumes that original function instead of the overwritten variable.
        try:
            unit, stmt, source, _ = self._packet(site, registrar.qualname, (raw, slot))
            return any(self.ctx.slots.get_atom(i).qualname == registrar.qualname
                       and self.reaches(unit, stmt.func_var, stmt, i) for i in source.positives)
        except (Refused, Interference):
            return False

    def _constructed(self, site, token, cls, source, dst):
        intern = self.ctx.slots
        obj = intern.get_atom(token)
        require(obj.kind is ids.AtomKind.INSTANCE and obj.class_qualname == cls
                and obj.alloc_stmt_id == site and self.ev.allocations.get((site, cls)) == token,
                "allocation")
        require(token in self.raw.read(dst).positives, "constructor_result")
        actual = self.ctx.s._constructed_instances.get(token)
        require(actual in source.positives and intern.get_atom(actual) ==
                ids.AtomDescriptor(ids.AtomKind.CLASS, cls), "class_token")
        require(self.raw.supported(site, cls) and (site, cls) in self.ev.exact, "class_edge")

    def allocation(self, site, token, cls):
        if site not in self.w.layout or cls not in self.w.classes:
            return False
        return self._prove(("allocation", site, token, cls), self._allocation, site, token, cls)

    def _allocation(self, site, token, cls):
        try:
            unit, st, source, dst = self._packet(site, cls)
            self._constructed(site, token, cls, source, dst)
            factory = self.ctx.s._constructed_instances[token]
            require(self.reaches(unit, st.func_var, st, factory), "class_operand")
            require(self.member(cls, "__init__"), "constructor")
            writes = [self.w.index.writes.get(c, ()) for c in self.w.order(cls)]
            require(all("__new__" not in row for row in writes), "custom_new")
            init = self.w.member(cls, "__init__")
            if init:
                require(not init.guarded and init.binding == "method" and
                        self.w.confirmed_method(cls, "__init__", init) and
                        compatible(init.scope.param_sig, st, True) and
                        self.raw.supported(site, init.scope.qualname), "initializer")
            else:
                require(not st.pos_args and not st.kw_args and
                        all("__init__" not in row for row in writes), "object_init")
            return self.entered(unit)
        except (Refused, Interference):
            return False

    def _edge(self, site, host, token):
        """A real incoming edge. For a method, pin the actual bound receiver."""
        name = host.qualname
        unit, st, src, dst = self._packet(site, name)
        for index in src.positives:
            obj = self.ctx.slots.get_atom(index)
            if obj.kind is ids.AtomKind.FUNCTION:
                if token is not None or obj.qualname != name:
                    continue
                if compatible(host.param_sig, st, False) and self.reaches(unit, st.func_var, st, index):
                    return unit
            elif obj.kind is ids.AtomKind.BOUND_METHOD and obj.qualname == name:
                actual = obj.receiver_atom
                if actual is None or token is not None and actual != token:
                    continue
                atom = self.ctx.slots.get_atom(actual)
                if atom.kind is not ids.AtomKind.INSTANCE or atom.alloc_stmt_id is None:
                    continue
                if self.ev.allocations.get((atom.alloc_stmt_id, atom.class_qualname)) != actual:
                    continue
                label = name.rpartition(".")[2]
                if (compatible(host.param_sig, st, True) and self.member(atom.class_qualname, label)
                        and self.reaches(unit, st.func_var, st, index)):
                    return unit
            elif obj.kind is ids.AtomKind.CLASS and name.endswith(".__init__"):
                cls = obj.qualname
                actual = self.ev.allocations.get((site, cls))
                if actual is None or token is not None and actual != token:
                    continue
                init = self.w.member(cls, "__init__")
                if not init or init.scope is not host or init.guarded or init.binding != "method":
                    continue
                self._constructed(site, actual, cls, src, dst)
                if (compatible(host.param_sig, st, True) and self.member(cls, "__init__")
                        and self.reaches(unit, st.func_var, st, index)):
                    return unit
        raise Refused("callee_identity")

    def entered(self, host, token=None, *, site=None, trail=()):
        """Trace ordinary ingress to a signed module, excluding rootless cycles."""
        if site is not None and site not in self.w.layout:
            return False
        if self.ctx is None or host is None or host.scope_id in trail or len(trail) >= 24:
            return False
        key = "entry", host.scope_id, token, site
        return self._prove(key, self._entered, host, token, site, trail)

    def _entered(self, host, token, site, trail):
        if (self.ctx.signed(host.qualname) is not host or host.module_qualname in self.ev.polluted
                or host.scope_id in self.ev.visited):
            return False
        if host.kind is ir.ScopeKind.MODULE:
            return token is None and site is None
        if host.kind is ir.ScopeKind.CLASS:
            outer = self.w.definitions.get(host.qualname)
            return (token is None and site is None and outer is not None
                    and self.live(*outer) and self.entered(outer[0], trail=(*trail, host.scope_id)))
        sites = (site,) if site is not None else self.incoming.get(host.qualname, ())
        for incoming in sites:
            try:
                caller = self._edge(incoming, host, token)
            except (Refused, Interference):
                continue
            if self.entered(caller, trail=(*trail, host.scope_id)):
                return True
        return False

    def _argument(self, target, label, caller, allocation, token):
        """Replay an actual direct local constructor argument into this formal."""
        name = allocation.target
        if not name or self.w.single(caller, name) is not allocation:
            return False
        raw = support.local(self.raw, caller, name)
        if token not in raw.positives:
            return False
        for site in self.incoming.get(target.qualname, ()):
            source, op = self.w.layout[site]
            if source is not caller or site <= allocation.stmt_id:
                continue
            if not self.entered(target, site=site):
                continue
            values = self.raw.cell(ids.make_call_target_slot_desc(site)).positives
            for index in values:
                atom = self.ctx.slots.get_atom(index)
                if atom.kind is ids.AtomKind.CLASS:
                    init = self.w.member(atom.qualname, "__init__")
                    if not init or init.scope is not target:
                        continue
                elif (atom.kind not in (ids.AtomKind.FUNCTION, ids.AtomKind.BOUND_METHOD)
                      or atom.qualname != target.qualname):
                    continue
                if not self.reaches(caller, op.func_var, op, index):
                    continue
                implicit = atom.kind is not ids.AtomKind.FUNCTION
                shape = bind(Member(target, "method", False), op, None, arguments(op), bound=implicit)
                if shape and (name, label) in shape[1]:
                    return True
        return False

    def root(self, place, slot, token, cls, site):
        """A loaded field, return, or copied value must replay its own links."""
        kind, owner, label = place
        if kind != "v" or not self.allocation(site, token, cls):
            return False
        unit = self.w.units.get(owner)
        if not unit:
            return False
        try:
            cell = support.local(self.raw, unit, label)
            require(cell.slot == slot and token in cell.positives, "anchor")
            caller, st = self.w.layout[site]
            if caller is unit and st.target == label:
                return self.w.single(unit, label) is st
            sig = unit.param_sig
            params = (*sig.posonly_params, *sig.pos_or_kw_params) if sig else ()
            if not sig or self.w.binding.get((owner, label)):
                return False
            if params and params[0] == label and self.entered(unit, token):
                return True
            return self._argument(unit, label, caller, st, token)
        except (Refused, Interference):
            return False

    def _fresh_store(self, cls, label, token, at):
        """One signed store to a local constructor result, in the same body."""
        ctx = self.ctx
        site = ctx.slots.get_atom(token).alloc_stmt_id
        if at is None or site not in self.w.layout:
            return None
        source, creation = self.w.layout[site]
        unit, _ = self.w.layout[at.stmt_id]
        if (source is not unit or not isinstance(creation, ir.IRCallStmt)
                or self.w.single(unit, at.base_var) is not creation or creation.target != at.base_var
                or not self.allocation(site, token, cls)):
            return None
        watch = {}
        try:
            seq = checks.order(ctx, cls, watch)
            if seq != self.w.order(cls) or not checks.guard.literal_default(ctx, seq, label, watch):
                return None
            checks._check(ctx, seq, label, watch)
            checks.integrity.validate(ctx, seq, label, watch, field=True, strict=True)
            store = None
            for item in checks.guard._stores(ctx, label):
                owner, _ = self.w.layout[item.stmt_id]
                if (owner is unit and item.base_var == at.base_var
                        and site < item.stmt_id <= at.stmt_id and store is None):
                    store = item
                else:
                    checks.guard._separate(ctx, item, seq, watch, strict=True)
            return store if not any(v.v_heur for v in watch.values()) else None
        except Interference:
            return None

    def field(self, cls, label, token, *, expected=None, at=None):
        """Return the supported field values for an initializer or fresh local store."""
        if token is None or not self.current():
            return frozenset()
        st = self._check(cls, label, True)
        local = st is None
        if local:
            st = self._fresh_store(cls, label, token, at)
        if st is None or expected is not None and expected is not st:
            return frozenset()
        unit, _ = self.w.layout[st.stmt_id]
        if not self.live(unit, st):
            return frozenset()
        if not local and (not unit.qualname.endswith(".__init__")
                          or not self.entered(unit, token)):
            return frozenset()
        try:
            op = single((x for x in self.raw.stores[label] if x.stmt_id == st.stmt_id), "store")
            f = self.ctx.s._frames
            require(op.scope_id == unit.scope_id and not op.provenance_bit and not op.synthetic_entry
                    and f.live(op) and not f.conditional(op), "active_store")
            receiver = support.local(self.raw, unit, st.base_var)
            require(op.dst_slot == receiver.slot and token in receiver.positives, "store_token")
            src = support.local(self.raw, unit, st.value_var)
            require(op.src_slot == src.slot and src.positives, "stored_value")
            cell = self.raw.cell(ids.make_field_slot_desc(token, label))
            values = src.positives & cell.positives
            if isinstance(at, ir.IRLoadAttr):
                host, _ = self.w.layout[at.stmt_id]
                require(token in self._slot(host, at.base_var).positives, "load_token")
                result = self._load(host, at)
                values &= result.positives
            return values
        except (Refused, Interference):
            return frozenset()
