"""Proof inputs reconstructed exclusively from the parser, IR and a settled native state."""
from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Mapping

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.contract_store import Write
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver as Engine
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value
from pythonstan.tcb_core.options import ContractKind, ContractQuery

Watch = dict[ids.SlotId, Value]
Unit = ir.IRScopeUnit


def _trees(s: Engine, modules: Mapping[ScopeId, ast.Module]):
    for uid, scope in sorted(s._scopes.items()):
        if scope.kind is ir.ScopeKind.MODULE and uid in modules:
            yield scope.module_qualname, modules[uid], scope.file_path.endswith("/__init__.py")


def _static_class(scope: Unit, statement: ir.IRClassDef) -> bool:
    return not (
        statement.base_vars or statement.metaclass_var or statement.decorator_vars
        or statement.keyword_vars or scope.free_vars
    )


def _span(stmt):
    if isinstance(stmt, ast.AST):
        return stmt.lineno, stmt.col_offset, stmt.end_lineno, stmt.end_col_offset
    loc = stmt.span
    return loc.start_line, loc.start_col, loc.end_line, loc.end_col


class ProofIndex:
    """A verifier may request reads but never receives raw model values or trace data."""

    def __init__(
        self, s: Engine, modules: Mapping[ScopeId, ast.Module], hashes: Mapping[str, str],
    ) -> None:
        self.s = s
        self.lens = Lens.from_trees(_trees(s, modules), hashes)
        self.slots = s._intern
        self.by_stmt: dict[StmtId, tuple[Unit, ir.IRStmt]] = {}
        self.at = defaultdict(list)
        self.writers = defaultdict(list)
        self.bindings = defaultdict(list)
        self.uses = defaultdict(list)
        self.class_nodes = {}
        self.module = {}
        self.tampered = set()
        self.residuals: frozenset[str] = frozenset()
        self.dynamic_syntax: dict[str, bool] = {}
        self.package_reads = None
        self.package_sources = {}
        self.stores = defaultdict(list)
        self.property_writes = {}
        self.blocked_classes = set()
        self.count = s.contracts.count
        self._index()
        self._dynamic_stores()
        self.queries = defaultdict(list)
        for q in s._plan.queries:
            self.queries[q.scope, q.kind].append(q)

    def _index(self):
        for u in self.s._scopes.values():
            mod = u.module_qualname
            if u.kind is ir.ScopeKind.MODULE:
                self.module[mod] = u
                if self.s._mro_module_tampered(mod):
                    self.tampered.add(mod)
            self.bindings[u.qualname].append(u)
            for st in u.stmts:
                self.by_stmt[st.stmt_id] = u, st
                self.at[u.scope_id, _span(st)].append(st)
                for v in ir.stmt_write_vars(st):
                    self.writers[u.scope_id, v].append(st)
                for v in ir.stmt_read_vars(st):
                    self.uses[u.scope_id, v].append(st)
                if isinstance(st, ir.IRStoreAttr):
                    self.stores[st.attr_name].append(st)
                if isinstance(st, ir.IRClassDef):
                    self.class_nodes[st.child_scope_id] = u, st

    def _dynamic_stores(self):
        """Refuse dynamic writes to a definition in any method in its declaring module."""
        for mod, tree in self.lens.modules.items():
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call) or not node.args:
                    continue
                if isinstance(node.func, ast.Name) and node.func.id in {"setattr", "delattr"}:
                    self._block_owner(mod, node.args[0])
                if isinstance(node.func, ast.Attribute) and node.func.attr in {"__setattr__", "__delattr__"}:
                    self._block_owner(mod, node.args[0])

    def _block_owner(self, mod, expr):
        if not isinstance(expr, ast.Name):
            return
        for table in (self.lens.classes, self.lens.defs):
            name = self.lens.resolve(mod, expr.id, table)
            if name is not None:
                self.blocked_classes.add(name)

    def signed(self, name: str) -> Unit | None:
        candidates = self.bindings.get(name, ())
        if len(candidates) != 1 or name in self.blocked_classes:
            return None
        u = candidates[0]
        if u.module_qualname in self.tampered or name in self.lens.ambiguous:
            return None
        return u

    def requests(self, u: Unit, kind: ContractKind) -> tuple[ContractQuery, ...]:
        bare = u.qualname.removeprefix("src.")
        keys = (u.qualname, bare) if u.qualname != bare else (bare,)
        return tuple(q for k in keys for q in self.queries.get((k, kind), ()))

    def single(self, u: Unit, name: str, before: StmtId | None = None):
        rows = self.writers.get((u.scope_id, name), ())
        if len(rows) != 1 or (before is not None and rows[0].stmt_id >= before):
            return None
        return rows[0]

    def statement(self, u: Unit, span, kind):
        matched = [st for st in self.at.get((u.scope_id, span), ()) if isinstance(st, kind)]
        return matched[0] if len(matched) == 1 else None

    def anchor(self, st: ir.IRStmt) -> ids.SlotId | None:
        return self.slots._slot_map.get(ids.make_anchor_slot_desc(st.stmt_id))

    def source(self, u: Unit, name: str) -> ids.SlotId:
        return self.s._variable(u, name)

    def read(self, slot: ids.SlotId, watch: Watch) -> Value:
        v = self.s.get_slot_val(slot)
        watch[slot] = v
        return v

    def sole(self, slot: ids.SlotId, watch: Watch) -> ids.AtomId | None:
        v = self.read(slot, watch)
        if len(v.v_exact) != 1 or v.v_heur or v.omega_open:
            return None
        return ids.AtomId(next(iter(v.v_exact)))

    def callee(self, call: ir.IRCallStmt, watch: Watch):
        slot = self.slots._slot_map.get(ids.make_call_target_slot_desc(call.stmt_id))
        atom = self.sole(slot, watch) if slot is not None else None
        return None if atom is None else self.slots.get_atom(atom)

    def simple_class(self, q: str) -> Unit | None:
        cls = self.signed(q)
        if cls is None or cls.scope_id not in self.class_nodes:
            return None
        parent, definition = self.class_nodes[cls.scope_id]
        if parent.kind is not ir.ScopeKind.MODULE or not _static_class(cls, definition):
            return None
        if self.single(parent, definition.target_var) is not definition:
            return None
        if self._custom_lookup(cls) or not self._intact(cls):
            return None
        return cls

    def _custom_lookup(self, cls: Unit) -> bool:
        hooks = {"__getattr__", "__getattribute__", "__new__", "__setattr__", "__delattr__"}
        return not hooks.isdisjoint(cls.local_vars)

    def _intact(self, cls: Unit) -> bool:
        return self.s._attribute_writes.isdisjoint({
            "__dict__", "__bases__", "__class__", "__code__", "__defaults__", "__kwdefaults__",
            "__new__", "__init__", "__getattribute__", "__getattr__", "__setattr__", "__delattr__"
        }) and cls.qualname not in self.blocked_classes

    def commit_at(self, family, st, val, watch, *, narrow=False):
        slot = self.anchor(st)
        if slot is None or not watch or not val.v_exact or val.v_heur or val.omega_open:
            return None
        if any(v.v_heur for v in watch.values()):
            return None
        return Write(family, slot, val, tuple(sorted(watch.items())), narrow)
