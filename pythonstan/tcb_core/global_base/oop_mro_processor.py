"""Resolve closed class hierarchies, super proxies, and descriptor bindings."""

from __future__ import annotations

from collections import Counter, deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import chain
from typing import Literal, Protocol, TypeAlias

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as lattice
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.intern_table import AtomId, AtomKind, SessionInternTable
from pythonstan.tcb_core.options import MRODescriptorMode, PointerAnalysisOptions
from pythonstan.utils.immutable_map import ImmutableMap

_DEFAULT_OPTIONS, _UNLOCATED = PointerAnalysisOptions(), StmtId(0)
_OBJECT_GETATTRIBUTE = "builtins.object.__getattribute__"
_Value: TypeAlias = lattice.ProductLatticeVal
_Norm: TypeAlias = lattice.ConstantQuotientNormalizer
_Alloc: TypeAlias = Callable[[AtomId], AtomId]
_Mro: TypeAlias = tuple[AtomId, ...]
_BOTTOM, _exact = _Value.bottom(), _Value.from_exact_atom
ConstructorPhase: TypeAlias = Literal["__new__", "__init__"]
_Activate = Callable[[AtomId, AtomId, bool, ConstructorPhase], _Value]
_CallOps: TypeAlias = tuple[_Alloc, _Activate]


def merge_c3_mro_tracks(sequences: Sequence[_Mro]) -> _Mro | None:
    """Merge ordered class lists according to Python's C3 precedence rules."""
    rows: list[deque[AtomId]] = list(map(deque, filter(None, sequences)))
    tails = Counter(chain.from_iterable(row[1:] for row in sequences))
    order: list[AtomId] = []
    while rows:
        if (head := next((row[0] for row in rows if not tails[row[0]]), None)) is None:
            return None
        order.append(head)
        for row in rows:
            if row[0] == head:
                row.popleft()
                if row:
                    tails[row[0]] -= 1
        rows = list(filter(None, rows))
    return tuple(order)


def linearize_c3_bases(
    cls_atom: AtomId, bases_lookup: Callable[[AtomId], _Mro | None]
) -> _Mro | None:
    """Linearize a base graph lazily, stopping at missing or inconsistent evidence."""
    done, discovered = dict[AtomId, _Mro](), {cls_atom}
    pending = [(cls_atom, bases_lookup(cls_atom))]
    while pending:
        cls, bases = pending[-1]
        if bases is None:
            return None
        missing = next((base for base in bases if base not in done), None)
        if missing is not None:
            if missing in discovered:
                return None
            discovered.add(missing)
            pending.append((missing, bases_lookup(missing)))
            continue
        tracks = [done[base] for base in bases]
        merged = tracks[0] if len(tracks) == 1 else merge_c3_mro_tracks([*tracks, bases])
        if merged is None:
            return None
        done[cls] = (cls, *merged)
        pending.pop()
    return done[cls_atom]


def compute_c3_mro(cls_atom: AtomId, direct_bases: Mapping[AtomId, _Mro]) -> tuple[_Mro, bool]:
    """Return exact C3 or a stable reachable-base inventory with an open flag."""
    if (order := linearize_c3_bases(cls_atom, direct_bases.get)) is not None:
        return order, False
    seen, pending = dict[AtomId, None](), [cls_atom]
    while pending:
        node = pending.pop()
        if node not in seen:
            seen[node] = None
            pending.extend(reversed(direct_bases.get(node, ())))
    return tuple(seen), True


@dataclass(frozen=True, slots=True)
class ClassLayout:
    """Class namespace snapshot with independently verified direct member facts."""

    bases: _Mro = ()
    members: ImmutableMap[str, _Value] = field(default_factory=ImmutableMap.empty)
    bases_open: bool = False
    namespace_open: bool = False
    default_metaclass: bool = True
    definite_members: frozenset[str] = frozenset()
    definite_absent_members: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class DescriptorBinding:
    """Trusted wrapper payload or custom descriptor hook facts."""

    function: AtomId | None = None
    getter: AtomId | None = None
    data: bool = False


@dataclass(frozen=True, slots=True)
class FieldEvidence:
    """Instance field facts, separating definite presence from possible presence."""

    value: _Value
    definite: bool = False


@dataclass(frozen=True, slots=True)
class SuperBinding:
    """The lexical defining class, captured runtime class, and original receiver."""

    defining_cls: AtomId
    runtime_cls: AtomId
    receiver: AtomId


class SolverMutatorPort(Protocol):
    """Read instance storage and route modeled descriptor or attribute calls."""

    def read_field(self, receiver: AtomId, name: str, site: StmtId) -> FieldEvidence: ...
    def invoke(self, function: AtomId, args: _Mro, site: StmtId) -> _Value: ...


@dataclass(frozen=True, slots=True)
class _AttributeSite:
    receiver: AtomId
    runtime_class: AtomId
    stmt_id: StmtId
    solver: SolverMutatorPort

    @property
    def on_class(self) -> bool:
        return self.receiver == self.runtime_class


class OOPMROProcessor:
    """Resolve heads and suffixes only when their order and namespaces are known."""

    def __init__(
        self,
        intern: SessionInternTable,
        norm: _Norm,
        opts: PointerAnalysisOptions = _DEFAULT_OPTIONS,
    ) -> None:
        self._intern, self._norm, self.opts = intern, norm, opts
        self._classes, self._runtime = dict[AtomId, ClassLayout](), dict[AtomId, AtomId | None]()
        self._descriptors: dict[AtomId, DescriptorBinding] = {}
        self._proxies: dict[AtomId, SuperBinding] = {}

    def register_class(self, cls: AtomId, layout: ClassLayout) -> None:
        """Publish an observed class layout. Unknown parent layouts stay open."""
        if self._intern.get_atom(cls).kind is not AtomKind.CLASS:
            raise ValueError("Only a class atom has a class layout")
        self._classes[cls] = layout

    def register_receiver(self, receiver: AtomId, runtime_cls: AtomId | None) -> None:
        """Record verified runtime identity. Conflicting or unknown types stay open."""
        previous = self._runtime.get(receiver, runtime_cls)
        self._runtime[receiver] = runtime_cls if previous == runtime_cls else None

    def register_descriptor(self, atom: AtomId, binding: DescriptorBinding) -> None:
        """Publish explicit descriptor facts associated with a wrapper or descriptor object."""
        getter = binding.getter
        if getter is not None and self._intern.get_atom(getter).kind not in _PLAIN_FUNCTIONS:
            raise ValueError("A known descriptor getter must identify a concrete function")
        self._descriptors[atom] = binding

    def get_super_binding(self, atom: AtomId) -> SuperBinding | None:
        """Read trusted metadata for a proxy produced in this session."""
        return self._proxies.get(atom)

    def _open(self, site: StmtId, receiver: AtomId | None = None) -> _Value:
        port = self._intern.intern_port(
            ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, site, receiver)
        )
        return _Value.from_open_port(port)

    def _mro(self, cls: AtomId) -> _Mro | None:
        bases = {candidate: layout.bases for candidate, layout in self._classes.items()}
        order, opened = compute_c3_mro(cls, bases)
        layouts = map(self._classes.__getitem__, order)
        if opened or any(layout.bases_open or not layout.default_metaclass for layout in layouts):
            return None
        return order

    def _receiver_order(self, receiver: AtomId) -> _Mro | None:
        kind = self._intern.get_atom(receiver).kind
        if kind is AtomKind.CLASS:
            return self._mro(receiver)
        if kind is AtomKind.INSTANCE and (runtime := self._runtime.get(receiver)) is not None:
            return self._mro(runtime)
        return None

    def handle_class_call(
        self,
        cls: AtomId,
        site: StmtId,
        *,
        allocate: _Alloc,
        activate: _Activate,
        arguments_empty: bool | None = None,
    ) -> _Value:
        """Plan default type.__call__ using callbacks that own binding and activation."""
        order = self._mro(cls)
        if order is None or self.opts.mro_and_descriptor_mode is MRODescriptorMode.DISABLED:
            return self._open(site, cls)
        if (new := self._member(order, "__new__", site)) is None:
            return self._default_call((cls, site), order, (allocate, activate), arguments_empty)
        if (hook := self._known_function(new)) is None:
            return self._open_member(new, cls, site)
        return self._initialize_new(cls, activate(hook, cls, True, "__new__"), activate, site)

    def _default_call(
        self, loc: tuple[AtomId, StmtId], order: _Mro, fns: _CallOps, empty: bool | None
    ) -> _Value:
        (cls, site), (alloc, act) = loc, fns
        has_open_anc = any(self._classes[anc].namespace_open for anc in order)
        init = self._member(order, "__init__", site)
        if init is None and empty is not True and not has_open_anc:
            return _BOTTOM if empty is False else self._open(site, cls)
        receiver = alloc(cls)
        if not self._accept_default_instance(receiver):
            return self._open(site, receiver)
        if init is not None and init.v_exact.is_empty() and not init.omega_open.is_empty():
            return _exact(receiver).join(init, self._norm)
        res = self._initialize(init, receiver, act, site, True)
        return res.join(self._open(site, cls), self._norm) if has_open_anc else res

    def _accept_default_instance(self, receiver: AtomId) -> bool:
        inst = self._intern.get_atom(receiver)
        ok = self.opts.heap_context_depth != 0 or inst.heap_context_id == ids.ROOT_CTX_ID
        return inst.kind is AtomKind.INSTANCE and ok

    def _open_member(self, value: _Value, owner: AtomId | None, site: StmtId) -> _Value:
        return _Value(omega_open=value.omega_open.union(self._open(site, owner).omega_open))

    def _known_function(self, value: _Value) -> AtomId | None:
        if not value.is_closed_exact() or len(value.v_exact) != 1:
            return None
        atom = AtomId(next(iter(value.v_exact)))
        return atom if self._intern.get_atom(atom).kind in _PLAIN_FUNCTIONS else None

    def _initialize_new(
        self, cls: AtomId, values: _Value, activate: _Activate, site: StmtId
    ) -> _Value:
        def initialize(owner: AtomId) -> _Value:
            runtime = self._runtime.get(owner)
            if runtime is None or (order := self._mro(runtime)) is None:
                return _exact(owner).join(self._open(site, owner), self._norm)
            init = self._member(order, "__init__", site) if cls in order else None
            return self._initialize(init, owner, activate, site, values.v_exact.contains(owner))

        return self._bind_candidates(values, initialize)

    def _initialize(
        self, init: _Value | None, owner: AtomId, activate: _Activate, site: StmtId, exact: bool
    ) -> _Value:
        if init is None:
            return _exact(owner)
        if (hook := self._known_function(init)) is None:
            return self._open_member(init, owner, site)
        ret = activate(hook, owner, exact, "__init__")
        src = _from_source(_exact(owner), ret, ids.NONE_ATOM_ID)
        return replace(src, omega_open=ret.omega_open)

    def _make_proxy(self, defining: AtomId, receiver: AtomId, site: StmtId) -> _Value:
        order = self._receiver_order(receiver)
        if order is None or defining not in order:
            return self._open(site, receiver)
        identity = self._intern.intern_super_proxy(defining, order[0], receiver)
        self._proxies[identity] = SuperBinding(defining, order[0], receiver)
        return _exact(identity)

    def resolve_super_proxy(
        self,
        defining_cls: AtomId,
        receiver_val: _Value,
        intern: SessionInternTable,
        *,
        site: StmtId = _UNLOCATED,
    ) -> _Value:
        """Construct a validated lexical/runtime receiver pair for every possible receiver."""
        if intern is not self._intern:
            raise ValueError("Super identities belong to the processor's intern table")
        if self.opts.mro_and_descriptor_mode is MRODescriptorMode.DISABLED:
            return self._open_member(receiver_val, None, site)
        return self._bind_candidates(
            receiver_val, lambda r: self._make_proxy(defining_cls, r, site)
        )

    def _bind_candidates(self, source: _Value, bind: Callable[[AtomId], _Value]) -> _Value:
        result = _Value(omega_open=source.omega_open)
        for atom in map(AtomId, source.all_known_atoms()):
            result = result.join(_from_source(bind(atom), source, atom), self._norm)
        return result

    def _member(self, order: _Mro, name: str, site: StmtId) -> _Value | None:
        for cls in order:
            layout = self._classes[cls]
            value, present = layout.members.get(name), name in layout.definite_members
            absent = name in layout.definite_absent_members
            if layout.namespace_open and (not present or absent):
                if absent and (present, value) == (False, None):
                    continue
                return self._open(site, cls)
            if value is not None or present:
                return value if value not in (None, _BOTTOM) else self._open(site, cls)
        return None

    def _super_attr(
        self, proxy: SuperBinding, name: str, site: StmtId, solver: SolverMutatorPort
    ) -> _Value:
        order = self._mro(proxy.runtime_cls)
        if order is None or proxy.defining_cls not in order or name == "__class__":
            return self._open(site, proxy.receiver)
        suffix = order[order.index(proxy.defining_cls) + 1 :]
        access = _AttributeSite(proxy.receiver, proxy.runtime_cls, site, solver)
        return self._read_members(self._member(suffix, name, site), access)

    def _read_members(self, members: _Value | None, access: _AttributeSite) -> _Value:
        if members is None:
            return self._open(access.stmt_id, access.receiver)
        return self._bind_candidates(members, lambda atom: self._bind_member(atom, access))

    def _bind_member(self, atom: AtomId, access: _AttributeSite) -> _Value:
        kind = self._intern.get_atom(atom).kind
        if kind is AtomKind.FUNCTION:
            recv = None if access.on_class else access.receiver
            return self._bind_function(atom, recv, access.stmt_id)
        binding = self._descriptors.get(atom)
        if binding is not None and self.opts.mro_and_descriptor_mode is _FULL_DESCRIPTORS:
            return self._read_descriptor(atom, access, binding, kind)
        if kind is AtomKind.INSTANCE and self._is_data(atom) is False:
            return _exact(atom)
        if binding is not None or kind in _DYNAMIC_MEMBERS or kind in _DESCRIPTOR_KINDS:
            return self._open(access.stmt_id, atom)
        return _exact(atom)

    def _bind_function(self, atom: AtomId, receiver: AtomId | None, site: StmtId) -> _Value:
        info = self._intern.get_atom(atom)
        if info.kind not in _PLAIN_FUNCTIONS:
            return self._open(site, atom)
        if receiver is not None:
            desc = replace(info, kind=AtomKind.BOUND_METHOD, receiver_atom=receiver)
            atom = self._intern.intern_atom(desc)
        return _exact(atom)

    def _read_descriptor(
        self, atom: AtomId, access: _AttributeSite, binding: DescriptorBinding, kind: AtomKind
    ) -> _Value:
        site = access.stmt_id
        if kind in (AtomKind.CLASSMETHOD_DESC, AtomKind.STATICMETHOD_DESC):
            if binding.function is None:
                return self._open(site, atom)
            receiver = access.runtime_class if kind is AtomKind.CLASSMETHOD_DESC else None
            return self._bind_function(binding.function, receiver, site)
        property_read = kind is AtomKind.PROPERTY_DESC
        if property_read and access.on_class:
            return _exact(atom)
        if (getter := binding.getter) is None:
            return self._open(site, atom) if self._is_data(atom) else _exact(atom)
        instance = ids.NONE_ATOM_ID if access.on_class else access.receiver
        arguments = (instance,) if property_read else (atom, instance, access.runtime_class)
        return access.solver.invoke(getter, arguments, site)

    def _data_status(self, members: _Value | None) -> bool | None:
        if members is None:
            return False
        st = {self._is_data(AtomId(a)) for a in members.all_known_atoms()}
        return next(iter(st)) if members.is_closed_exact() and len(st) == 1 else None

    def _no_desc_hooks(self, qual: str) -> bool:
        cls = next((c for c in self._classes if self._intern.get_atom(c).qualname == qual), None)
        if cls is None or (order := self._mro(cls)) is None:
            return False
        return all(self._member(order, h, StmtId(-1)) is None for h in ("__get__", "__set__"))

    def _is_data(self, atom: AtomId) -> bool | None:
        desc, kind = self._intern.get_atom(atom), self._intern.get_atom(atom).kind
        if kind is AtomKind.PROPERTY_DESC:
            return True
        if (binding := self._descriptors.get(atom)) is not None:
            return binding.data
        qual = desc.class_qualname
        if kind is AtomKind.INSTANCE and qual and self._no_desc_hooks(qual):
            return False
        return None if kind in _DYNAMIC_MEMBERS else False

    def resolve_attr_load(
        self, recv_atom: AtomId, attr_name: str, site: StmtId, solver: SolverMutatorPort
    ) -> _Value:
        """Resolve a witnessed class member or apply the ordinary instance and super rules."""
        if self.opts.mro_and_descriptor_mode is MRODescriptorMode.DISABLED:
            return self._open(site, recv_atom)
        if (proxy := self.get_super_binding(recv_atom)) is not None:
            return self._super_attr(proxy, attr_name, site, solver)
        order = self._receiver_order(recv_atom)
        if order is None or (recv_atom == order[0] and attr_name.startswith("__")):
            return self._open(site, recv_atom)
        access = _AttributeSite(recv_atom, order[0], site, solver)
        direct = access.on_class and attr_name in self._classes[recv_atom].definite_members
        if not direct and not self._standard_instance_lookup(order, site):
            return self._open(site, recv_atom)
        member = self._member(order, attr_name, site)
        if access.on_class:
            return self._read_members(member, access)
        return self._instance_attr(member, attr_name, access)

    def _standard_instance_lookup(self, order: _Mro, site: StmtId) -> bool:
        if (hook := self._member(order, "__getattribute__", site)) is None:
            return True
        if (function := self._known_function(hook)) is None:
            return False
        desc = self._intern.get_atom(function)
        return desc.kind is AtomKind.BUILTIN_FUNC and desc.qualname == _OBJECT_GETATTRIBUTE

    def _instance_attr(self, member: _Value | None, name: str, access: _AttributeSite) -> _Value:
        receiver, site = access.receiver, access.stmt_id
        if (status := self._data_status(member)) is None:
            assert member is not None
            return self._open_member(member, receiver, site)
        if status:
            return self._read_members(member, access)
        field = access.solver.read_field(receiver, name, site)
        if field.definite:
            return field.value if field.value != _BOTTOM else self._open(site, receiver)
        return field.value.join(self._read_members(member, access), self._norm)


_FULL_DESCRIPTORS = MRODescriptorMode.FULL_C3_AND_DESCRIPTORS
_DYNAMIC_MEMBERS = frozenset((AtomKind.INSTANCE, AtomKind.CLASS, AtomKind.CLASS_REP))
_DESCRIPTOR_KINDS = (AtomKind.PROPERTY_DESC, AtomKind.CLASSMETHOD_DESC, AtomKind.STATICMETHOD_DESC)
_PLAIN_FUNCTIONS = frozenset((AtomKind.FUNCTION, AtomKind.BUILTIN_FUNC))


def _from_source(value: _Value, source: _Value, atom: AtomId) -> _Value:
    exact = value.v_exact if source.v_exact.contains(atom) else AdaptiveBitSet.empty()
    heuristic = value.all_known_atoms() if source.v_heur.contains(atom) else value.v_heur
    return _Value(exact, heuristic, value.omega_open)
