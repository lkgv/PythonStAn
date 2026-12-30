"""Local class linearization, descriptor lookup, and symbolic class hooks."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    OpenBoundaryPort,
    OpenPortKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.local_refine import meta_descriptor_ops
from pythonstan.tcb_core.local_refine.local_state import (
    FieldSlotKey,
    LocalExecState,
    WriteEventId,
    _unique_exact,
    write_weak_heap_entry,
)
from pythonstan.tcb_core.local_refine.meta_descriptor_ops import (
    DescriptorKind as DescriptorKind,
    MROLinearizationResult as MROLinearizationResult,
    _atoms,
    _attr,
    _class_ids,
    _mro,
    c3_linearize_mro as c3_linearize_mro,
    classify_descriptor_slot as classify_descriptor_slot,
)
from pythonstan.tcb_core.protocols import SymbolIndexView
from pythonstan.utils.immutable_map import ImmutableSet

_State = LocalExecState
_Value = ProductLatticeVal
_BOTTOM = ProductLatticeVal.bottom()
_exact = ProductLatticeVal.from_exact_atom


@dataclass(slots=True)
class _MetaView:
    state: _State
    index: SymbolIndexView | None
    intern: SessionInternTable
    norm: ConstantQuotientNormalizer

    def opened(self, atom: AtomId | None, site: StmtId | None = None) -> _Value:
        if site is None and atom is not None:
            site = self.intern.get_atom(atom).alloc_stmt_id
        port = self.intern.intern_port(
            OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, StmtId(0) if site is None else site, atom)
        )
        return _Value.from_open_port(port)

    def store(self, key: FieldSlotKey, value: _Value, site: StmtId) -> None:
        entry = value, ImmutableSet.singleton(WriteEventId(site))
        self.state = write_weak_heap_entry(self.state, key, entry, self.norm)

    def uncertain(self, owner: AtomId, site: StmtId) -> _Value:
        value = self.opened(owner, site)
        self.store(FieldSlotKey(owner, "any_key", "*"), value, site)
        return value

    def member(self, cls: AtomId, name: str) -> _Value:
        value = _attr(self.state, cls, name)
        if value != _BOTTOM or self.index is None:
            return value
        atom = self.index.resolve_qualname(f"{self.intern.get_atom(cls).qualname}.{name}")
        return _BOTTOM if atom is None else _exact(atom)

    def declared(self, cls_name: str, name: str) -> bool:
        if cls_name == "builtins.property" and name in {"__get__", "__set__"}:
            return True
        cls = self.intern.intern_atom(AtomDescriptor(AtomKind.CLASS, cls_name))
        mro = _mro(cls, self.state, self.intern)
        return any(_atoms(self.member(base, name)) for base in mro.mro_classes)

    def descriptor(self, atom: AtomId) -> DescriptorKind:
        return meta_descriptor_ops._descriptor(self, atom)

    def lookup(self, mro: MROLinearizationResult, name: str) -> _Value:
        return meta_descriptor_ops._lookup(self, mro, name)

    def verified_member(self, suffix: tuple[AtomId, ...], name: str) -> _Value:
        return meta_descriptor_ops._verified_member(self, suffix, name)

    def super_order(self, receiver: AtomId) -> tuple[AtomId, ...]:
        return meta_descriptor_ops._super_order(self, receiver)

    def read_super(self, proxy: AtomId, name: str) -> _Value:
        return meta_descriptor_ops._read_super(self, proxy, name)

    def bind_super(self, atom: AtomId, owner: AtomId, runtime: AtomId) -> _Value:
        return meta_descriptor_ops._bind_super(self, atom, owner, runtime)

    def bind(self, descriptor: AtomId, owner: AtomId, kind: DescriptorKind) -> _Value:
        return meta_descriptor_ops._bind(self, descriptor, owner, kind)

    def read_class(
        self, mro: MROLinearizationResult, owner: AtomId, name: str, own: _Value
    ) -> _Value:
        return meta_descriptor_ops._read_class(self, mro, owner, name, own)

    def getattr_fallback(self, mro: MROLinearizationResult, owner: AtomId) -> _Value:
        return meta_descriptor_ops._getattr_fallback(self, mro, owner)

    def getattribute_boundary(self, owner: AtomId, mro: MROLinearizationResult) -> _Value | None:
        return meta_descriptor_ops._getattribute_boundary(self, owner, mro)

    def read_receiver(
        self, owner: AtomId, name: str, linearize: Callable[[AtomId], MROLinearizationResult]
    ) -> _Value:
        return meta_descriptor_ops._read_receiver(self, owner, name, linearize)

    def hook(self, cls: AtomId, name: str, owner: AtomId, *args: _Value) -> None:
        qualified = f"{self.intern.get_atom(cls).qualname}.{name}"
        index = self.index
        assert index is not None
        scopes = (index.get_scope_unit(sid) for sid in index.scope_ids_in_project())
        scope = next((unit for unit in scopes if unit.qualname == qualified), None)
        if scope is not None and scope.param_sig is not None:
            sig = scope.param_sig
            initial = dict(zip((*sig.posonly_params, *sig.pos_or_kw_params), args, strict=False))
            self.replay(scope, owner, initial, prepare=name == "__prepare__")
        elif _atoms(self.member(cls, name)):
            self.uncertain(owner, StmtId(0))

    def register_bases(
        self, cls_atom: AtomId, defn: ir.IRClassDef, child: ir.IRScopeUnit
    ) -> _Value:
        total = _BOTTOM
        site = defn.stmt_id
        parent = child.parent_scope_id if child.parent_scope_id is not None else child.scope_id
        for i, name in enumerate(defn.base_vars):
            value = self.state.env_map.get((parent, name)) or self.opened(cls_atom, site)
            self.store(FieldSlotKey(cls_atom, "tuple_idx", f"tuple#{i}"), value, site)
            total = total.join(value, self.norm)
        self.store(FieldSlotKey(cls_atom, "attr", "__bases__"), total, site)
        if defn.metaclass_var is not None:
            meta = self.state.env_map.get((parent, defn.metaclass_var)) or self.opened(cls_atom)
            for atom in _atoms(meta):
                self.hook(atom, "__prepare__", cls_atom, _exact(atom))
        return total

    def intercepts(self, cls: AtomId, attr: str) -> bool:
        mro = _mro(cls, self.state, self.intern)
        attrs = map(self.descriptor, _atoms(self.lookup(mro, attr)))
        if not mro.is_exact_closed or DescriptorKind.DATA_DESCRIPTOR in attrs:
            return True
        setters = _atoms(self.lookup(mro, "__setattr__"))
        return any(
            self.intern.get_atom(atom).qualname != "builtins.object.__setattr__" for atom in setters
        )

    def publish_namespace(self, scope: ir.IRScopeUnit, cls_atom: AtomId, site: StmtId) -> bool:
        attrs = {
            name: val for (sid, name), val in self.state.env_map.items() if sid == scope.scope_id
        }
        # For strict lookup, replay must establish the entire namespace itself.
        closed = not attrs and all(
            isinstance(stmt, (ir.IRAssignConst, ir.IRFuncDef, ir.IRCopyVar)) for stmt in scope.stmts
        )
        self.replay(scope, cls_atom, attrs)
        for name, value in sorted(attrs.items()):
            if name.isidentifier():
                self.publish_member(cls_atom, name, value, site)
        return closed and "__slots__" not in attrs

    def publish_member(self, cls_atom: AtomId, name: str, value: _Value, site: StmtId) -> None:
        self.store(FieldSlotKey(cls_atom, "attr", name), value, site)
        label = AtomDescriptor(AtomKind.CONST_STR, repr(name), const_val=name)
        name_value = _exact(self.intern.intern_atom(label))
        for atom in _atoms(value):
            args = (_exact(atom), _exact(cls_atom), name_value)
            for cls in _class_ids(self.state, atom, self.intern):
                self.hook(cls, "__set_name__", cls_atom, *args)

    def replay(
        self, scope: ir.IRScopeUnit, owner: AtomId, env: dict[str, _Value], prepare: bool = False
    ) -> None:
        returned = (
            {s.value_var for s in scope.stmts if isinstance(s, ir.IRReturnStmt)}
            if prepare
            else set()
        )
        for stmt in scope.stmts:
            if not isinstance(stmt, ir.IRReturnStmt):
                self.replay_statement(scope.qualname, stmt, owner, env, returned)

    def replay_statement(
        self,
        scope: str,
        stmt: ir.IRStmt,
        owner: AtomId,
        env: dict[str, _Value],
        returned: set[str | None],
    ) -> None:
        match stmt:
            case ir.IRAssignConst(target=target, lit_kind=kind, lit_val=lit):
                const = None if isinstance(lit, float) else lit
                desc = AtomDescriptor(AtomKind[f"CONST_{kind.name}"], repr(lit), const_val=const)
                env[target] = _exact(self.intern.intern_atom(desc))
            case ir.IRFuncDef(target_var=target, decorator_vars=()):
                desc = AtomDescriptor(AtomKind.FUNCTION, f"{scope}.{target}")
                env[target] = _exact(self.intern.intern_atom(desc))
            case ir.IRCopyVar(source=source, target=target) if source in env:
                env[target] = env[source]
            case ir.IRStoreAttr(base_var=base, value_var=source) if base in env and source in env:
                self.replay_store(stmt, env[base], env[source])
            case ir.IRAllocObj(target=target, alloc_kind="dict") if target in returned:
                self.replay_namespace(stmt, owner, env)
            case _:
                unknown = self.uncertain(owner, stmt.stmt_id)
                env.update(dict.fromkeys(ir.stmt_write_vars(stmt), unknown))

    def replay_store(self, stmt: ir.IRStoreAttr, receiver: _Value, value: _Value) -> None:
        for recv in _atoms(receiver):
            self.store(FieldSlotKey(recv, "attr", stmt.attr_name), value, stmt.stmt_id)

    def replay_namespace(self, stmt: ir.IRAllocObj, owner: AtomId, env: dict[str, _Value]) -> None:
        for label_var, item in zip(stmt.key_vars, stmt.elem_vars, strict=False):
            atom = _unique_exact(env.get(label_var, _BOTTOM))
            label = self.intern.get_atom(atom).const_val if atom is not None else None
            if isinstance(label, str) and item in env:
                self.store(FieldSlotKey(owner, "attr", label), env[item], stmt.stmt_id)
            else:
                self.uncertain(owner, stmt.stmt_id)


def _plain_class_definition(defn: ir.IRClassDef) -> bool:
    custom_header = defn.metaclass_var is not None or defn.decorator_vars or defn.keyword_vars
    synthesized_layout = defn.is_dataclass or defn.is_enum or defn.slots_names is not None
    return not (custom_header or synthesized_layout)


class LocalMetaInterpreter:
    """Resolve local class and descriptor behavior without evaluating source."""

    def linearize_class_mro(
        self,
        cls_atom: AtomId,
        state: LocalExecState,
        sym_index: SymbolIndexView,
        intern: SessionInternTable,
    ) -> MROLinearizationResult:
        """Linearize known direct bases and expose any incompleteness."""
        return _mro(cls_atom, state, intern)

    def materialize_metaclass_effects(
        self,
        cls_atom: AtomId,
        class_def: ir.IRClassDef,
        state: LocalExecState,
        sym_index: SymbolIndexView,
        intern: SessionInternTable,
        norm: ConstantQuotientNormalizer,
        *,
        namespace_metadata_complete: bool = False,
    ) -> LocalExecState:
        """Record class effects and certify a namespace only from complete lowering."""
        view = _MetaView(state, sym_index, intern, norm)
        try:
            scope = sym_index.get_scope_unit(class_def.child_scope_id)
        except KeyError:
            view.uncertain(cls_atom, class_def.stmt_id)
            return view.state
        site = class_def.stmt_id
        total = view.register_bases(cls_atom, class_def, scope)
        replayed = view.publish_namespace(scope, cls_atom, site)
        supported = namespace_metadata_complete and replayed and _plain_class_definition(class_def)
        stamp = _BOTTOM if supported else view.opened(cls_atom, site)
        view.store(FieldSlotKey(cls_atom, "tuple_idx", "$class_namespace"), stamp, site)
        for base in _atoms(total):
            view.hook(base, "__init_subclass__", cls_atom, _exact(cls_atom))
        return view.state

    def resolve_super(
        self,
        defining_val: _Value,
        recv_val: _Value,
        state: _State,
        sym_index: SymbolIndexView,
        intern: SessionInternTable,
        norm: ConstantQuotientNormalizer,
        *,
        site: StmtId | None = None,
    ) -> tuple[_Value, bool]:
        """Build a compatible proxy from one verified class and receiver identity."""
        view = _MetaView(state, sym_index, intern, norm)
        value = _Value(omega_open=defining_val.omega_open.union(recv_val.omega_open))
        defining, receiver = _unique_exact(defining_val), _unique_exact(recv_val)
        if (
            defining is not None
            and receiver is not None
            and defining in (order := view.super_order(receiver))
        ):
            return _exact(intern.intern_super_proxy(defining, order[0], receiver)), False
        return value.join(view.opened(receiver, site), norm), True

    def resolve_attribute_read(
        self,
        recv_val: ProductLatticeVal,
        attr_name: str,
        state: LocalExecState,
        sym_index: SymbolIndexView,
        intern: SessionInternTable,
        norm: ConstantQuotientNormalizer,
    ) -> tuple[ProductLatticeVal, bool]:
        """Read with data descriptor, instance, non-data descriptor, and fallback order."""
        view = _MetaView(state, sym_index, intern, norm)

        def linearize(cls: AtomId) -> MROLinearizationResult:
            return self.linearize_class_mro(cls, state, sym_index, intern)

        result = ProductLatticeVal(omega_open=recv_val.omega_open)
        may_error = bool(result.omega_open)
        for owner in _atoms(recv_val):
            value = view.read_receiver(owner, attr_name, linearize)
            may_error |= not _atoms(value) or not value.omega_open.is_empty()
            if not recv_val.v_exact.contains(owner):
                value = replace(value, v_exact=_BOTTOM.v_exact, v_heur=value.all_known_atoms())
            result = result.join(value, norm)
        return result, may_error

    def has_intercepting_write_protocol(
        self,
        recv_val: ProductLatticeVal,
        attr_name: str,
        state: LocalExecState,
        intern: SessionInternTable,
    ) -> bool:
        """Conservatively flag data descriptors or non-object setattr methods."""
        if not recv_val.is_closed_exact():
            return True
        view = _MetaView(state, None, intern, ConstantQuotientNormalizer(intern))
        for owner in _atoms(recv_val):
            classes = _class_ids(state, owner, intern)
            if not classes or any(view.intercepts(cls, attr_name) for cls in classes):
                return True
        return False
