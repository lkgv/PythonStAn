"""Compare executable registration and live view oracles to the dictionary domain."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal as Val,
)
from pythonstan.tcb_core.local_refine.domains.dict_view_domain import (
    DictMapVal,
    DictViewState,
    KeySig,
)
from pythonstan.tcb_core.local_refine.domains.tuple_seq_domain import TupleExact
from pythonstan.tcb_core.options import AbstractInterpOptions
from pythonstan.utils.immutable_map import ImmutableMap


class CmdA:
    pass


class CmdB:
    pass


def handle_a() -> str:
    return "a"


def handle_b() -> str:
    return "b"


@dataclass
class _Registry:
    intern: SessionInternTable = field(default_factory=SessionInternTable)
    opts: AbstractInterpOptions = field(default_factory=AbstractInterpOptions)
    norm: ConstantQuotientNormalizer = field(init=False)
    ids: dict[object, AtomId] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.norm = ConstantQuotientNormalizer(self.intern)

    def atom(self, key: object, kind: AtomKind, label: str) -> AtomId:
        if key not in self.ids:
            desc = AtomDescriptor(kind, label, StmtId(len(self.ids) + 1))
            self.ids[key] = self.intern.intern_atom(desc)
        return self.ids[key]

    def assign(
        self, store: DictMapVal, cls: type[object], handler: Callable[[], str]
    ) -> DictMapVal:
        key = self.atom(cls, AtomKind.CLASS, cls.__name__)
        value = self.atom(handler, AtomKind.FUNCTION, handler.__name__)
        sig = KeySig.from_atom(key, self.intern)
        assert sig is not None and sig.kind == "class"
        return store.store(
            sig, Val.from_exact_atom(key), Val.from_exact_atom(value), self.opts, self.norm
        )


def test_probe_class_identity_get_is_the_exact_native_call_target() -> None:
    native = {CmdA: handle_a, CmdB: handle_b}
    registry = _Registry()
    state = DictMapVal.empty()
    for key, fn in native.items():
        state = registry.assign(state, key, fn)
    signature = KeySig.from_atom(registry.ids[CmdA], registry.intern)
    assert signature is not None
    actual = native.get(CmdA)
    assert actual is not None and actual() == "a"
    result = state.lookup_get_with_default(
        signature, Val.from_exact_atom(NONE_ATOM_ID), registry.norm
    )
    assert result == Val.from_exact_atom(registry.ids[actual])
    assert registry.ids[handle_b] not in result.v_exact and NONE_ATOM_ID not in result.v_exact
    assert state.unknown_key_val == Val.bottom()


def test_probe_existing_items_view_reads_mutations_as_paired_alternatives() -> None:
    native: dict[type[object], Callable[[], str]] = {CmdA: handle_a}
    items = native.items()
    registry = _Registry()
    owner = registry.intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "registry", StmtId(1)))
    stores: ImmutableMap[AtomId, DictMapVal] = ImmutableMap.empty()
    snapshot = registry.assign(DictMapVal.empty(), CmdA, handle_a)
    stores = stores.put(owner, snapshot)
    view = DictViewState(owner, "items")

    native[CmdA] = handle_b
    native[CmdB] = handle_a
    changed = registry.assign(registry.assign(snapshot, CmdA, handle_b), CmdB, handle_a)
    keys = {
        TupleExact((Val.from_exact_atom(registry.ids[k]), Val.from_exact_atom(registry.ids[v])))
        for k, v in items
    }
    before = view.project(stores, registry.intern, registry.norm)
    after = view.project(stores.put(owner, changed), registry.intern, registry.norm)
    assert before == (
        TupleExact(
            (Val.from_exact_atom(registry.ids[CmdA]), Val.from_exact_atom(registry.ids[handle_a]))
        ),
    )
    assert after is not None
    assert len(after) == 2 and set(after) == keys
