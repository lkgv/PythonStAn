"""Session-local integer identities for atoms, slots, contexts, and open boundaries."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Final, NewType

from pythonstan.graph.cfg_model import ScopeId, StmtId

AtomId = NewType("AtomId", int)
SlotId = NewType("SlotId", int)
PortId = NewType("PortId", int)
CertId = NewType("CertId", int)

NONE_ATOM_ID: Final = AtomId(0)
TRUE_ATOM_ID: Final = AtomId(1)
FALSE_ATOM_ID: Final = AtomId(2)
STR_TOP_ID: Final = AtomId(3)
INT_TOP_ID: Final = AtomId(4)
ROOT_CTX_ID: Final = 0


class AtomKind(Enum):
    """Kinds of finite abstract objects stored by the analyzer."""

    INSTANCE = "Instance"
    CLASS = "Class"
    FUNCTION = "Function"
    BOUND_METHOD = "BoundMethod"
    MODULE = "Module"
    GENERATOR = "Generator"
    BUILTIN_FUNC = "BuiltinFunc"
    CONST_INT = "ConstInt"
    CONST_STR = "ConstStr"
    CONST_FLOAT = "ConstFloat"
    CONST_BOOL = "ConstBool"
    CONST_NONE = "ConstNone"
    CONST_BYTES = "ConstBytes"
    STR_TOP = "StrTop"
    INT_TOP = "IntTop"
    CLASS_REP = "ClassRep"
    COROUTINE = "Coroutine"
    DICT_VIEW = "DictView"
    SUPER_PROXY = "SuperProxy"
    PARTIAL_CALLABLE = "PartialCallable"
    OPERATOR_CALLABLE = "OperatorCallable"
    PROPERTY_DESC = "PropertyDesc"
    CLASSMETHOD_DESC = "ClassMethodDesc"
    STATICMETHOD_DESC = "StaticMethodDesc"
    FLOAT_TOP = "FloatTop"


class SlotKind(Enum):
    """Storage locations and producer identities in the abstract graph."""

    VAR = "Var"
    PARAM = "Param"
    RET = "Ret"
    CELL = "Cell"
    FIELD_CONST = "FieldConst"
    FIELD_ANY = "FieldAny"
    TUPLE_IDX = "TupleIdx"
    PRODUCER_ANCHOR = "ProducerAnchor"
    VERSIONED_PROD = "VersionedProd"
    CLOSURE_CELL = "ClosureCell"
    DICT_IDENTITY_KEY = "DictIdentityKey"
    CALL_TARGET_ANCHOR = "CallTargetAnchor"


class OpenPortKind(Enum):
    """Reasons an analysis boundary may include values outside its model."""

    EXT_OPEN_TOP = "ExtOpenTop"
    UNRESOLVED_PARAM = "UnresolvedParam"
    EXTERNAL_CALLER = "ExternalCaller"
    UNRESOLVED_CONFIG = "UnresolvedConfig"
    EXTERNAL_MUT = "ExternalMut"
    DYNAMIC_EVAL = "DynamicEval"
    TRUNCATED_SLICE = "TruncatedSlice"
    SYNTAX_RESIDUAL = "SyntaxResidual"
    DESERIALIZE_TAINT = "DeserializeTaint"
    UNBOUND_LOCAL = "UnboundLocal"
    OPEN_STAR_KWARG = "OpenStarKwarg"
    OPEN_CONTAINER_LOOKUP = "OpenContainerLookup"
    OPEN_LOOP_ACCUM = "OpenLoopAccum"
    OPEN_DECORATOR_CLOSURE = "OpenDecoratorClosure"


@dataclass(frozen=True, slots=True)
class AtomDescriptor:
    """Stable semantic identity of an abstract object."""

    kind: AtomKind
    qualname: str
    alloc_stmt_id: StmtId | None = None
    class_qualname: str | None = None
    const_val: int | str | bool | bytes | None = None
    receiver_atom: AtomId | None = None
    heap_context_id: int = field(default=ROOT_CTX_ID, repr=False)


@dataclass(frozen=True, slots=True)
class SlotDescriptor:
    """Stable slot identity including optional producer version information."""

    kind: SlotKind
    owner_id: int
    key_label: str
    version_tag: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class OpenBoundaryPort:
    """An unresolved boundary at a source site and optional target object."""

    kind: OpenPortKind
    site_stmt_id: StmtId
    target_atom: AtomId | None = None


class SessionInternTable:
    """Own all identities for one analysis session.

    Invariants:
        IDs follow insertion order and stable built-in atoms occupy the first
        five entries. Each kind of ID references its own descriptor sequence.
    """

    def __init__(self) -> None:
        self._atoms = [
            AtomDescriptor(AtomKind.CONST_NONE, "None"),
            AtomDescriptor(AtomKind.CONST_BOOL, "True", const_val=True),
            AtomDescriptor(AtomKind.CONST_BOOL, "False", const_val=False),
            AtomDescriptor(AtomKind.STR_TOP, "builtins.str"),
            AtomDescriptor(AtomKind.INT_TOP, "builtins.int"),
        ]
        self._atom_map = {desc: AtomId(i) for i, desc in enumerate(self._atoms)}
        self._slots: list[SlotDescriptor] = []
        self._slot_map: dict[SlotDescriptor, SlotId] = {}
        self._ports: list[OpenBoundaryPort] = []
        self._port_map: dict[OpenBoundaryPort, PortId] = {}
        self._contexts: list[tuple[int, ...]] = [()]
        self._context_map: dict[tuple[int, ...], int] = {(): ROOT_CTX_ID}
        self._const_str: list[AtomId] = []
        self._const_int: list[AtomId] = []
        self._next_cert = 1

    def intern_atom(self, desc: AtomDescriptor) -> AtomId:
        """Return the existing or newly assigned identity for an atom."""
        if not 0 <= desc.heap_context_id < len(self._contexts):
            raise IndexError(desc.heap_context_id)
        known = self._atom_map.get(desc)
        if known is not None:
            return known
        aid = AtomId(len(self._atoms))
        self._atom_map[desc] = aid
        self._atoms.append(desc)
        if desc.kind is AtomKind.CONST_STR:
            self._const_str.append(aid)
        elif desc.kind is AtomKind.CONST_INT:
            self._const_int.append(aid)
        return aid

    def intern_super_proxy(self, defining: AtomId, runtime: AtomId, receiver: AtomId) -> AtomId:
        """Identify a proxy by its defining class, runtime class, and receiver."""
        return self.intern_atom(
            AtomDescriptor(
                AtomKind.SUPER_PROXY,
                f"$super:{defining}:{runtime}",
                class_qualname="builtins.super",
                receiver_atom=receiver,
            )
        )

    def get_atom(self, aid: AtomId) -> AtomDescriptor:
        """Look up the descriptor for a valid atom ID."""
        if aid < 0:
            raise IndexError(aid)
        return self._atoms[aid]

    def atom_count(self) -> int:
        """Return the number of allocated atom IDs."""
        return len(self._atoms)

    def intern_slot(self, desc: SlotDescriptor) -> SlotId:
        """Return the existing or newly assigned identity for a slot."""
        known = self._slot_map.get(desc)
        if known is not None:
            return known
        sid = SlotId(len(self._slots))
        self._slot_map[desc] = sid
        self._slots.append(desc)
        return sid

    def get_slot(self, sid: SlotId) -> SlotDescriptor:
        """Look up the descriptor for a valid slot ID."""
        if sid < 0:
            raise IndexError(sid)
        return self._slots[sid]

    def slot_count(self) -> int:
        """Return the number of allocated slot IDs."""
        return len(self._slots)

    def intern_port(self, port: OpenBoundaryPort) -> PortId:
        """Return the existing or newly assigned identity for a boundary."""
        known = self._port_map.get(port)
        if known is not None:
            return known
        pid = PortId(len(self._ports))
        self._port_map[port] = pid
        self._ports.append(port)
        return pid

    def get_port(self, pid: PortId) -> OpenBoundaryPort:
        """Look up the descriptor for a valid boundary ID."""
        if pid < 0:
            raise IndexError(pid)
        return self._ports[pid]

    def intern_context(self, tokens: tuple[int, ...]) -> int:
        """Return the session-local ID of an ordered context."""
        known = self._context_map.get(tokens)
        if known is not None:
            return known
        ctx_id = len(self._contexts)
        self._context_map[tokens] = ctx_id
        self._contexts.append(tokens)
        return ctx_id

    def get_context(self, ctx_id: int) -> tuple[int, ...]:
        """Look up the tokens for a valid context ID."""
        if ctx_id < 0:
            raise IndexError(ctx_id)
        return self._contexts[ctx_id]

    def alloc_cert_id(self) -> CertId:
        """Issue a fresh certificate identity."""
        cert = CertId(self._next_cert)
        self._next_cert += 1
        return cert

    def const_atom_count(self) -> int:
        """Return the size of the concrete int and string atom pools."""
        return len(self._const_int) + len(self._const_str)

    def const_str_atom_ids(self) -> tuple[AtomId, ...]:
        """Return interned concrete string atoms in numeric order."""
        return tuple(self._const_str)

    def const_int_atom_ids(self) -> tuple[AtomId, ...]:
        """Return interned concrete integer atoms in numeric order."""
        return tuple(self._const_int)


def make_var_slot_desc(scope_id: ScopeId, var_name: str) -> SlotDescriptor:
    """Describe the slot for a variable in the given scope."""
    return SlotDescriptor(SlotKind.VAR, int(scope_id), var_name)


def make_field_slot_desc(obj_atom: AtomId, attr_or_any: str | None) -> SlotDescriptor:
    """Describe either a named field slot or an unknown-field slot."""
    if attr_or_any is None:
        return SlotDescriptor(SlotKind.FIELD_ANY, int(obj_atom), "*")
    return SlotDescriptor(SlotKind.FIELD_CONST, int(obj_atom), attr_or_any)


def make_anchor_slot_desc(stmt_id: StmtId) -> SlotDescriptor:
    """Describe the stable producer anchor of a statement."""
    return SlotDescriptor(SlotKind.PRODUCER_ANCHOR, int(stmt_id), "anchor")


def make_call_target_slot_desc(stmt_id: StmtId) -> SlotDescriptor:
    """Describe the callee slot for a call statement."""
    return SlotDescriptor(SlotKind.CALL_TARGET_ANCHOR, int(stmt_id), "callee")
