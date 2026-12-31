"""Local closure of the receiver type of a non-escaping method.

This never closes a call site or a negative reachability judgment. The proof is
rebuilt on the settled graph for one type projection. Every spelling of the
method must denote an immediately invoked, bound declaration. A class-level
alias, an unbound call, or an absent caller defeats the rule.
"""
from __future__ import annotations

from collections import defaultdict

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_calls_v31 import needs_receiver
from pythonstan.tcb_core.lattice import intern_table as ids


def _receiver(u):
    sig = u.param_sig
    if sig is None:
        return None
    args = sig.posonly_params + sig.pos_or_kw_params
    return args[0] if args else None


class BoundFormals:
    def __init__(self, solver):
        self.s = solver
        self.active = getattr(solver, "_plan", None) is not None and solver.settled_publication() is not None
        self.methods = defaultdict(list)
        self.reads = defaultdict(list)
        self.clobbered = set()
        self.hidden = set()
        self.reflective = set()
        self.exposed = set()
        self.reflection_sites = set()
        self.uses = defaultdict(list)
        self.defs = defaultdict(list)
        self.details = {}
        if self.active:
            self._build()

    def _external(self):
        for ident in self.s._external_roots:
            desc = self.s._intern.get_atom(ident)
            if desc.kind is ids.AtomKind.CLASS:
                self.exposed.add(desc.qualname)

    def _reflection(self, u, st):
        if isinstance(st, ir.IRLoadAttr) and st.attr_name in {"__dict__", "__func__"}:
            self.reflective.add(u.module_qualname)
        if not isinstance(st, ir.IRCallStmt) or not st.pos_args:
            return
        if st.func_var not in {"getattr", "setattr", "delattr", "vars"}:
            return
        self.reflective.add(u.module_qualname)
        self.reflection_sites.add(st.stmt_id)

    def _exposed_arguments(self):
        for item in self.s._dynamic:
            if item.stmt_id not in self.reflection_sites or not item.pos_arg_slots:
                continue
            source, _ = item.pos_arg_slots[0]
            for atom in self.s.get_slot_val(source).all_known_atoms():
                cls = self.s._intern.get_atom(ids.AtomId(atom))
                if cls.kind is ids.AtomKind.CLASS:
                    self.exposed.add(cls.qualname)

    def _build(self):
        self._external()
        for u in self.s._scopes.values():
            uid = u.scope_id
            for st in u.stmts:
                self._reflection(u, st)
                if isinstance(st, ir.IRLoadAttr):
                    self.reads[st.attr_name].append((u, st))
                if isinstance(st, ir.IRStoreAttr):
                    self.clobbered.add(st.attr_name)
                if isinstance(st, ir.IRAssignConst) and isinstance(st.lit_val, str):
                    self.hidden.add(st.lit_val)
                if isinstance(st, ir.IRFuncDef) and u.kind is ir.ScopeKind.CLASS:
                    self.methods[st.child_scope_id].append((u, st))
                for name in ir.stmt_read_vars(st):
                    self.uses[uid, name].append(st)
                for name in ir.stmt_write_vars(st):
                    self.defs[uid, name].append(st)
        self._exposed_arguments()

    def _direct(self, u, st):
        uses = self.uses[u.scope_id, st.target]
        if len(uses) != 1 or len(self.defs[u.scope_id, st.target]) != 1:
            return None
        call = uses[0]
        if not isinstance(call, ir.IRCallStmt) or call.func_var != st.target:
            return None
        slot = self.s._intern._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id))
        if slot is None:
            return None
        v = self.s.get_slot_val(slot)
        if v.v_heur or not v.v_exact:
            return None
        return call, [self.s._intern.get_atom(ids.AtomId(a)) for a in v.v_exact], v.is_closed_exact()

    @staticmethod
    def _only_bound(sig, call):
        # A call to the unbound function would necessarily raise before
        # body entry. Openness of another target cannot provide a receiver.
        return needs_receiver(sig, call)

    def _evidence(self, target, label, kind):
        covered = set()
        receivers = set()
        for u, st in self.reads[label]:
            data = self._direct(u, st)
            if data is None:
                return None
            call, atoms, closed = data
            if not closed and not self._only_bound(target.param_sig, call):
                return None
            for atom in atoms:
                if atom.kind is not ids.AtomKind.BOUND_METHOD or atom.receiver_atom is None:
                    return None
                if atom.qualname != target.qualname:
                    continue
                if self.s._intern.get_atom(atom.receiver_atom).kind is not kind:
                    return None
                covered.add((u.scope_id, call.stmt_id))
                receivers.add(atom.receiver_atom)
        uid = target.scope_id
        return receivers if covered and covered == self.s._callers.get(uid) else None

    def _decl(self, u):
        entries = self.methods.get(u.scope_id, ())
        if len(entries) != 1 or self.s._mro_module_tampered(u.module_qualname):
            return None
        cls, st = entries[0]
        if cls.qualname in self.exposed or u.module_qualname in self.reflective:
            return None
        return self._ordinary(u, cls, st.target_var)

    def _ordinary(self, u, cls, label):
        if label in self.hidden or label.startswith("__") or label in self.clobbered:
            return None
        if self.uses.get((cls.scope_id, label)) or len(self.defs[cls.scope_id, label]) != 1:
            return None
        member = self.s._descriptors.direct(cls.qualname, label)
        if member is None or member.target is not u or member.binding not in ("method", "classmethod"):
            return None
        return label, ids.AtomKind.CLASS if member.binding == "classmethod" else ids.AtomKind.INSTANCE

    def _check(self, u, name, value):
        if self.defs.get((u.scope_id, name)) or u.scope_id in self.s._implicit_targets:
            return "non-formal or implicit"
        if u.scope_id in self.s._caller_closure._escaped:
            return "open caller or escape"
        decl = self._decl(u)
        if decl is None or self.clobbered.intersection({"__class__", "__code__", "__bases__"}):
            return "ambiguous declaration"
        ids_seen = self._evidence(u, *decl)
        if not ids_seen or ids_seen != set(value.v_exact):
            return "no complete bound witness"
        return "receiver only"

    def proves(self, u, name, value, solved):
        if not solved or not self.active or _receiver(u) != name or not value.is_closed_exact() or not value.v_exact:
            return False
        reason = self._check(u, name, value)
        self.details[u.qualname] = reason
        return reason == "receiver only"
