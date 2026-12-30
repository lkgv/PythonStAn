"""Test C3 proofs and conservative boundaries at the global OOP processor."""

from __future__ import annotations

from dataclasses import replace
from itertools import pairwise

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.global_base.oop_mro_processor import (
    ClassLayout,
    ConstructorPhase,
    DescriptorBinding,
    FieldEvidence,
    OOPMROProcessor,
    compute_c3_mro,
    linearize_c3_bases,
)
from pythonstan.tcb_core.lattice.adaptive_bitset import AdaptiveBitSet
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    ROOT_CTX_ID,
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
from pythonstan.tcb_core.options import MRODescriptorMode, PointerAnalysisOptions
from pythonstan.utils.immutable_map import immutable_map_from_pairs

SITE = StmtId(82)


class RecordingPort:
    def __init__(self) -> None:
        self.field = FieldEvidence(ProductLatticeVal.bottom())
        self.reads: list[tuple[AtomId, str, StmtId]] = []
        self.calls: list[tuple[AtomId, tuple[AtomId, ...], StmtId]] = []
        self.results: dict[AtomId, ProductLatticeVal] = {}

    def read_field(self, receiver: AtomId, name: str, site: StmtId) -> FieldEvidence:
        self.reads.append((receiver, name, site))
        return self.field

    def invoke(self, function: AtomId, args: tuple[AtomId, ...], site: StmtId) -> ProductLatticeVal:
        self.calls.append((function, args, site))
        return self.results[function]


def _exact(atom: AtomId) -> ProductLatticeVal:
    return ProductLatticeVal.from_exact_atom(atom)


def _only(value: ProductLatticeVal) -> AtomId:
    assert value.is_closed_exact() and len(value.v_exact) == 1
    return AtomId(next(iter(value.v_exact)))


def _ids(intern: SessionInternTable, *names: str) -> tuple[AtomId, ...]:
    return tuple(intern.intern_atom(AtomDescriptor(AtomKind.CLASS, name)) for name in names)


def test_c3_diamond_order_matches_native_and_differs_from_depth_first() -> None:
    class Root:
        pass

    class Left(Root):
        pass

    class Right(Root):
        pass

    class Diamond(Left, Right):
        pass

    classes: tuple[type, ...] = (object, Root, Left, Right, Diamond)
    atoms = dict(zip(classes, map(AtomId, range(5)), strict=True))
    topology = {atoms[cls]: tuple(atoms[base] for base in cls.__bases__) for cls in classes}
    order, opened = compute_c3_mro(atoms[Diamond], topology)
    assert not opened and order == tuple(atoms[cls] for cls in Diamond.__mro__)
    assert order == (AtomId(4), AtomId(2), AtomId(3), AtomId(1), AtomId(0))


@pytest.mark.parametrize("defect", ["missing", "cycle", "repeated", "precedence"])
def test_non_c3_inputs_only_report_reachable_inventory(defect: str) -> None:
    root, left, right, a, b = tuple(map(AtomId, range(5)))
    graph = {root: (left, right), left: (a, b), right: (a, b), a: (), b: ()}
    match defect:
        case "missing":
            del graph[b]
        case "cycle":
            graph[a] = (root,)
        case "repeated":
            graph[left] = (a, a, b)
        case "precedence":
            graph[right] = (b, a)
    first = compute_c3_mro(root, graph)
    assert first == ((root, left, a, b, right), True)
    assert first == compute_c3_mro(root, dict(reversed(tuple(graph.items()))))


def test_shared_c3_walk_is_lazy_and_stack_safe() -> None:
    ancestry = tuple(map(AtomId, range(1100)))
    graph: dict[AtomId, tuple[AtomId, ...]] = {atom: (base,) for atom, base in pairwise(ancestry)}
    graph[ancestry[-1]] = ()
    assert linearize_c3_bases(ancestry[0], graph.get) == ancestry
    assert compute_c3_mro(ancestry[0], graph) == (ancestry, False)

    root, cycle, untouched = ancestry[:3]
    graph = {root: (cycle, untouched), cycle: (root,)}
    assert linearize_c3_bases(root, graph.__getitem__) is None
    assert compute_c3_mro(root, graph) == ((root, cycle, untouched), True)


def test_super_validates_receiver_class_identity_and_retains_provenance() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    engine = OOPMROProcessor(intern, norm)
    parent, child, foreign = _ids(intern, "pkg.Parent", "pkg.Child", "pkg.Foreign")
    for identity, bases in ((parent, ()), (child, (parent,)), (foreign, ())):
        engine.register_class(identity, ClassLayout(bases))
    left = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "left", class_qualname="pkg.Child"))
    right = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "right"))
    untracked = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "untracked", class_qualname="pkg.Child")
    )
    engine.register_receiver(left, child)
    engine.register_receiver(right, child)
    opened = intern.intern_port(OpenBoundaryPort(OpenPortKind.DYNAMIC_EVAL, StmtId(1)))
    source = ProductLatticeVal(
        v_exact=AdaptiveBitSet.singleton(left).add(untracked),
        v_heur=AdaptiveBitSet.singleton(right),
        omega_open=AdaptiveBitSet.singleton(opened),
    )
    result = engine.resolve_super_proxy(child, source, intern, site=SITE)
    assert len(result.v_exact) == len(result.v_heur) == 1 and result.omega_open.contains(opened)
    assert len(result.omega_open) == 2
    proxy = AtomId(next(iter(result.v_exact)))
    binding = engine.get_super_binding(proxy)
    assert binding is not None and (
        binding.defining_cls,
        binding.runtime_cls,
        binding.receiver,
    ) == (child, child, left)
    descriptor = intern.get_atom(proxy)
    assert descriptor == AtomDescriptor(
        AtomKind.SUPER_PROXY,
        f"$super:{child}:{child}",
        class_qualname="builtins.super",
        receiver_atom=left,
    )
    assert _only(engine.resolve_super_proxy(child, _exact(left), intern)) == proxy
    both = ProductLatticeVal(AdaptiveBitSet.singleton(left), AdaptiveBitSet.singleton(left))
    shared = engine.resolve_super_proxy(child, both, intern)
    assert shared.v_exact == shared.v_heur == AdaptiveBitSet.singleton(proxy)
    for invalid in (
        engine.resolve_super_proxy(foreign, _exact(left), intern),
        engine.resolve_super_proxy(child, _exact(NONE_ATOM_ID), intern),
    ):
        assert not invalid.all_known_atoms() and invalid.omega_open
    engine.register_receiver(left, parent)
    assert engine.resolve_super_proxy(child, _exact(left), intern).omega_open
    with pytest.raises(ValueError, match="intern table"):
        engine.resolve_super_proxy(child, _exact(left), SessionInternTable())
    with pytest.raises(ValueError, match="class atom"):
        engine.register_class(left, ClassLayout())


@pytest.mark.parametrize("uncertainty", ["base", "metaclass", "namespace", "shadow", "forged"])
def test_uncertainty_cannot_claim_an_exact_suffix(uncertainty: str) -> None:
    intern = SessionInternTable()
    engine = OOPMROProcessor(intern, ConstantQuotientNormalizer(intern))
    base, middle, child = _ids(intern, "pkg.Base", "pkg.Middle", "pkg.Child")
    method = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.Base.work"))
    engine.register_class(
        base, ClassLayout(members=immutable_map_from_pairs((("work", _exact(method)),)))
    )
    intermediate = ClassLayout((base,))
    match uncertainty:
        case "base":
            intermediate = replace(intermediate, bases_open=True)
        case "metaclass":
            intermediate = replace(intermediate, default_metaclass=False)
        case "namespace":
            intermediate = replace(intermediate, namespace_open=True)
        case "shadow":
            intermediate = replace(
                intermediate,
                members=immutable_map_from_pairs((("work", ProductLatticeVal.bottom()),)),
            )
    engine.register_class(middle, intermediate)
    engine.register_class(child, ClassLayout((middle,)))
    if uncertainty == "forged":
        proxy = intern.intern_atom(
            AtomDescriptor(
                AtomKind.SUPER_PROXY,
                f"$super:{child}:{child}",
                class_qualname="builtins.super",
                receiver_atom=child,
            )
        )
        assert engine.get_super_binding(proxy) is None
        assert engine.resolve_attr_load(proxy, "work", SITE, RecordingPort()).omega_open
        return
    resolved = engine.resolve_super_proxy(child, _exact(child), intern)
    if uncertainty in ("base", "metaclass"):
        assert resolved.omega_open and not resolved.all_known_atoms()
    else:
        unresolved = engine.resolve_attr_load(_only(resolved), "work", SITE, RecordingPort())
        assert unresolved.omega_open and not unresolved.all_known_atoms()


@pytest.mark.parametrize("mode", tuple(MRODescriptorMode))
def test_descriptor_mode_differential(mode: MRODescriptorMode) -> None:
    intern = SessionInternTable()
    opts = PointerAnalysisOptions(mro_and_descriptor_mode=mode)
    engine = OOPMROProcessor(intern, ConstantQuotientNormalizer(intern), opts)
    base, child = _ids(intern, "pkg.Base", "pkg.Child")
    method = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.Base.work"))
    wrapper = intern.intern_atom(AtomDescriptor(AtomKind.CLASSMETHOD_DESC, "pkg.Base.clswork"))
    engine.register_descriptor(wrapper, DescriptorBinding(function=method))
    engine.register_class(
        base,
        ClassLayout(
            members=immutable_map_from_pairs(
                (("work", _exact(method)), ("clswork", _exact(wrapper)))
            )
        ),
    )
    engine.register_class(child, ClassLayout((base,)))
    out = engine.resolve_super_proxy(child, _exact(child), intern)
    if mode is MRODescriptorMode.DISABLED:
        assert (
            out.omega_open
            and engine.resolve_attr_load(child, "work", SITE, RecordingPort()).omega_open
        )
        return
    proxy = _only(out)
    assert engine.resolve_attr_load(proxy, "work", SITE, RecordingPort()) == _exact(method)
    wrapped = engine.resolve_attr_load(proxy, "clswork", SITE, RecordingPort())
    if mode is MRODescriptorMode.C3_MRO_ONLY:
        assert wrapped.omega_open
    else:
        bound = intern.get_atom(_only(wrapped))
        assert bound.kind is AtomKind.BOUND_METHOD and bound.receiver_atom == child


def test_first_member_and_field_priority_follow_descriptor_evidence() -> None:
    intern = SessionInternTable()
    engine = OOPMROProcessor(intern, ConstantQuotientNormalizer(intern))
    base, child = _ids(intern, "pkg.Base", "pkg.Child")
    recv = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "receiver"))
    prop = intern.intern_atom(AtomDescriptor(AtomKind.PROPERTY_DESC, "pkg.Base.data"))
    shadow = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "19", const_val=19))
    getter = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.Base.data.fget"))
    engine.register_receiver(recv, child)
    engine.register_descriptor(prop, DescriptorBinding(getter=getter))
    items = immutable_map_from_pairs((("data", _exact(prop)), ("plain", _exact(getter))))
    engine.register_class(base, ClassLayout(members=items))
    engine.register_class(child, ClassLayout((base,)))
    port = RecordingPort()
    port.field = FieldEvidence(_exact(shadow), definite=True)
    port.results[getter] = _exact(NONE_ATOM_ID)
    assert engine.resolve_attr_load(recv, "data", SITE, port) == _exact(NONE_ATOM_ID)
    assert port.calls == [(getter, (recv,), SITE)] and not port.reads
    assert engine.resolve_attr_load(recv, "plain", SITE, port) == _exact(shadow)
    port.field = FieldEvidence(_exact(shadow))
    possibly_shadowed = engine.resolve_attr_load(recv, "plain", SITE, port)
    assert possibly_shadowed.is_closed_exact() and len(possibly_shadowed.v_exact) == 2
    face = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "'shadow'", const_val="shadow"))
    engine.register_class(
        child, ClassLayout((base,), immutable_map_from_pairs((("data", _exact(face)),)))
    )
    port.field = FieldEvidence(ProductLatticeVal.bottom())
    assert engine.resolve_attr_load(recv, "data", SITE, port) == _exact(face)


def test_partial_c3_property_uses_witnessed_presence_and_absence() -> None:
    intern = SessionInternTable()
    engine = OOPMROProcessor(intern, ConstantQuotientNormalizer(intern))
    base, child = _ids(intern, "pkg.Base", "pkg.Child")
    receiver = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "pkg.Child"))
    descriptor = intern.intern_atom(AtomDescriptor(AtomKind.PROPERTY_DESC, "pkg.Base.value"))
    getter = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.Base.get"))
    engine.register_descriptor(descriptor, DescriptorBinding(getter=getter))
    engine.register_receiver(receiver, child)
    engine.register_class(
        base, ClassLayout(members=immutable_map_from_pairs((("value", _exact(descriptor)),)),
                          namespace_open=True, definite_members=frozenset({"value"}),
                          definite_absent_members=frozenset({"__getattribute__"})),
    )
    child_layout = ClassLayout((base,), namespace_open=True,
                               definite_absent_members=frozenset({"__getattribute__", "value"}))
    port = RecordingPort()
    port.results[getter] = _exact(NONE_ATOM_ID)
    engine.register_class(child, child_layout)
    assert engine.resolve_attr_load(child, "value", SITE, port) == _exact(descriptor)
    assert not port.calls
    assert engine.resolve_attr_load(receiver, "value", SITE, port) == _exact(NONE_ATOM_ID)
    assert port.calls == [(getter, (receiver,), SITE)] and not port.reads

    port.calls.clear()
    for uncertain in (
        replace(child_layout, definite_absent_members=frozenset({"value"})),
        replace(child_layout, definite_absent_members=frozenset({"__getattribute__"})),
        replace(child_layout, definite_members=frozenset({"value"})),
        replace(child_layout, members=immutable_map_from_pairs((("value", _exact(descriptor)),))),
    ):
        engine.register_class(child, uncertain)
        assert engine.resolve_attr_load(receiver, "value", SITE, port).omega_open
    incomplete = ClassLayout((base,), definite_members=frozenset({"value"}))
    engine.register_class(child, incomplete)
    assert engine.resolve_attr_load(child, "value", SITE, port).omega_open
    assert not port.calls


@pytest.mark.parametrize(
    ("family", "binding", "opened"),
    [
        (AtomKind.STATICMETHOD_DESC, "unresolved", True),
        (AtomKind.STATICMETHOD_DESC, "invalid", True),
        (AtomKind.INSTANCE, "unknown", True),
        (AtomKind.INSTANCE, "ordinary", False),
        (AtomKind.INSTANCE, "unexpected-data", True),
    ],
)
def test_descriptor_shape_uncertainty_does_not_silently_bind(
    family: AtomKind,
    binding: str,
    opened: bool,
) -> None:
    intern = SessionInternTable()
    engine = OOPMROProcessor(intern, ConstantQuotientNormalizer(intern))
    base, child = _ids(intern, "pkg.Base", "pkg.Child")
    member = intern.intern_atom(AtomDescriptor(family, "pkg.Base.assigned"))
    attrs = immutable_map_from_pairs((("assigned", _exact(member)),))
    engine.register_class(base, ClassLayout(members=attrs))
    engine.register_class(child, ClassLayout((base,)))
    with pytest.raises(ValueError, match="concrete function"):
        engine.register_descriptor(member, DescriptorBinding(getter=NONE_ATOM_ID))
    match binding:
        case "unresolved" | "ordinary":
            engine.register_descriptor(member, DescriptorBinding())
        case "invalid":
            engine.register_descriptor(member, DescriptorBinding(function=NONE_ATOM_ID))
        case "unexpected-data":
            engine.register_descriptor(member, DescriptorBinding(data=True))
    proxy = _only(engine.resolve_super_proxy(child, _exact(child), intern))
    port = RecordingPort()
    selected = engine.resolve_attr_load(proxy, "assigned", SITE, port)
    if opened:
        assert selected.omega_open and not selected.all_known_atoms()
    else:
        assert selected == _exact(member)
    assert engine.resolve_attr_load(proxy, "absent", SITE, port).omega_open
    assert engine.resolve_attr_load(proxy, "__class__", SITE, port).omega_open
    assert not port.calls and not port.reads


def test_only_standard_class_attribute_lookup_can_be_selected() -> None:
    intern = SessionInternTable()
    engine = OOPMROProcessor(intern, ConstantQuotientNormalizer(intern))
    (base,) = _ids(intern, "pkg.Class")
    method = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.Class.work"))
    builtin = intern.intern_atom(
        AtomDescriptor(AtomKind.BUILTIN_FUNC, "builtins.object.__getattribute__")
    )
    port = RecordingPort()
    for hook in (builtin, method):
        members = immutable_map_from_pairs(
            (
                ("work", _exact(method)),
                ("__getattribute__", _exact(hook)),
            )
        )
        engine.register_class(base, ClassLayout(members=members))
        outcome = engine.resolve_attr_load(base, "work", SITE, port)
        if hook == builtin:
            assert outcome == _exact(method)
            assert engine.resolve_attr_load(base, "__mro__", SITE, port).omega_open
        else:
            assert outcome.omega_open


def test_definite_class_members_distinguish_class_and_instance_descriptor_reads() -> None:
    seen: list[str] = []

    class Resource:
        plain = 17

        @property
        def payload(self) -> int:
            seen.append("getter")
            raise AttributeError("payload")

        def __getattr__(self, name: str) -> str:
            seen.append(name)
            return "fallback"

    name = "payload"
    descriptor = Resource.__dict__[name]
    class_read: object = getattr(Resource, name)
    assert type(descriptor) is property and class_read is descriptor
    assert Resource.plain == 17 and not seen
    instance_read: object = getattr(Resource(), name)
    assert instance_read == "fallback" and seen == ["getter", "payload"]

    intern = SessionInternTable()
    processor = OOPMROProcessor(intern, ConstantQuotientNormalizer(intern))
    builtin, cls = _ids(intern, "builtins.object", "authored.Resource")
    processor.register_class(builtin, ClassLayout(namespace_open=True))
    atom = intern.intern_atom(AtomDescriptor(AtomKind.CONST_INT, "17", const_val=17))
    prop = intern.intern_atom(AtomDescriptor(AtomKind.PROPERTY_DESC, "authored.Resource.payload"))
    getter = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "authored.Resource.payload"))
    processor.register_descriptor(prop, DescriptorBinding(getter=getter))
    members = immutable_map_from_pairs((("payload", _exact(prop)), ("plain", _exact(atom))))
    layout = ClassLayout(
        (builtin,), members, namespace_open=True, definite_members=frozenset({"payload", "plain"})
    )
    processor.register_class(cls, layout)
    port = RecordingPort()
    assert processor.resolve_attr_load(cls, "plain", SITE, port) == _exact(atom)
    assert processor.resolve_attr_load(cls, name, SITE, port) == _exact(prop)
    receiver = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "authored.resource"))
    processor.register_receiver(receiver, cls)
    assert processor.resolve_attr_load(receiver, name, SITE, port).omega_open
    assert not port.calls and not port.reads
    processor.register_class(cls, replace(layout, default_metaclass=False))
    assert processor.resolve_attr_load(cls, "plain", SITE, port).omega_open


def test_definite_class_member_metadata_retains_missing_and_unproved_reads() -> None:
    intern = SessionInternTable()
    processor = OOPMROProcessor(intern, ConstantQuotientNormalizer(intern))
    child, base = _ids(intern, "authored.Child", "authored.Base")
    inherited = intern.intern_atom(AtomDescriptor(AtomKind.CONST_STR, "known", const_val="known"))
    members = immutable_map_from_pairs((("value", _exact(inherited)),))
    processor.register_class(base, ClassLayout(members=members))
    empty = ClassLayout((base,), namespace_open=True, definite_members=frozenset({"value"}))
    port = RecordingPort()
    processor.register_class(child, empty)
    assert processor.resolve_attr_load(child, "value", SITE, port).omega_open
    processor.register_class(
        child, replace(empty, members=members.put("value", ProductLatticeVal.bottom()))
    )
    assert processor.resolve_attr_load(child, "value", SITE, port).omega_open
    processor.register_class(child, replace(empty, members=members, definite_members=frozenset()))
    assert processor.resolve_attr_load(child, "value", SITE, port).omega_open
    processor.register_class(child, replace(empty, members=members))
    assert processor.resolve_attr_load(child, "value", SITE, port) == _exact(inherited)
    forged_dunder = replace(
        empty,
        members=members.put("__mro__", _exact(inherited)),
        definite_members=frozenset({"__mro__"}),
    )
    processor.register_class(child, forged_dunder)
    assert processor.resolve_attr_load(child, "__mro__", SITE, port).omega_open


@pytest.mark.parametrize(
    ("empty", "allocated", "closed"),
    [(True, True, True), (False, False, True), (None, False, False)],
)
def test_default_constructor_checks_only_proved_argument_presence(
    empty: bool | None, allocated: bool, closed: bool
) -> None:
    intern = SessionInternTable()
    engine = OOPMROProcessor(intern, ConstantQuotientNormalizer(intern))
    (cls,) = _ids(intern, "pkg.Bare")
    engine.register_class(cls, ClassLayout())
    receiver = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "fresh"))
    requests = []

    def allocate(kind: AtomId) -> AtomId:
        requests.append(kind)
        return receiver

    def activate(
        hook: AtomId, owner: AtomId, exact: bool, phase: ConstructorPhase
    ) -> ProductLatticeVal:
        raise AssertionError((hook, owner, exact, phase))

    result = engine.handle_class_call(
        cls, SITE, allocate=allocate, activate=activate, arguments_empty=empty
    )
    assert requests == ([cls] if allocated else [])
    assert result.is_closed_exact() is closed
    assert result.all_known_atoms() == (_exact(receiver).v_exact if allocated else AdaptiveBitSet())


@pytest.mark.parametrize(
    ("depth", "cloned", "accepted"), [(0, False, True), (0, True, False), (1, True, True)]
)
def test_default_constructor_checks_heap_projection_before_initializer(
    depth: int, cloned: bool, accepted: bool
) -> None:
    intern = SessionInternTable()
    engine = OOPMROProcessor(
        intern, ConstantQuotientNormalizer(intern), PointerAnalysisOptions(heap_context_depth=depth)
    )
    (cls,) = _ids(intern, "pkg.Resource")
    initializer = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.Resource.__init__"))
    engine.register_class(
        cls, ClassLayout(members=immutable_map_from_pairs((("__init__", _exact(initializer)),)))
    )
    ctx = intern.intern_context((29,)) if cloned else ROOT_CTX_ID
    receiver = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "pkg.Resource", SITE, heap_context_id=ctx)
    )
    activations = []

    def invoke(
        hook: AtomId, owner: AtomId, exact: bool, phase: ConstructorPhase
    ) -> ProductLatticeVal:
        activations.append((hook, owner, exact, phase))
        return _exact(NONE_ATOM_ID)

    result = engine.handle_class_call(cls, SITE, allocate=lambda _: receiver, activate=invoke)
    if accepted:
        assert result == _exact(receiver)
        assert activations == [(initializer, receiver, True, "__init__")]
    else:
        port = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXT_OPEN_TOP, SITE, receiver))
        assert result == ProductLatticeVal.from_open_port(port)
        assert activations == []


@pytest.mark.parametrize("mode", list(MRODescriptorMode))
def test_constructor_keeps_provenance_for_uncertain_initializer_returns(
    mode: MRODescriptorMode,
) -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    engine = OOPMROProcessor(intern, norm, PointerAnalysisOptions(mro_and_descriptor_mode=mode))
    (cls,) = _ids(intern, "pkg.Required")
    initializer = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.Required.__init__"))
    engine.register_class(
        cls, ClassLayout(members=immutable_map_from_pairs((("__init__", _exact(initializer)),)))
    )
    receiver = intern.intern_atom(AtomDescriptor(AtomKind.INSTANCE, "fresh"))
    source = intern.intern_port(OpenBoundaryPort(OpenPortKind.EXTERNAL_MUT, StmtId(83)))
    outcome = ProductLatticeVal.from_open_port(source)
    activations = []

    def invoke(
        hook: AtomId, owner: AtomId, exact: bool, phase: ConstructorPhase
    ) -> ProductLatticeVal:
        activations.append((hook, owner, exact, phase))
        return outcome

    first = engine.handle_class_call(cls, SITE, allocate=lambda _: receiver, activate=invoke)
    if mode is MRODescriptorMode.DISABLED:
        assert first.omega_open and not activations
        return
    assert first == outcome and activations == [(initializer, receiver, True, "__init__")]
    outcome = ProductLatticeVal(v_heur=AdaptiveBitSet.singleton(NONE_ATOM_ID))
    weak = engine.handle_class_call(cls, SITE, allocate=lambda _: receiver, activate=invoke)
    assert weak.v_heur.contains(receiver) and not weak.v_exact
    invalid = engine.handle_class_call(cls, SITE, allocate=lambda _: NONE_ATOM_ID, activate=invoke)
    assert invalid.omega_open and not invalid.all_known_atoms()
    assert len(activations) == 2


def test_unknown_new_runtime_preserves_return_atom_without_guessing_init() -> None:
    intern = SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    engine = OOPMROProcessor(intern, norm)
    (cls,) = _ids(intern, "pkg.Factory")
    factory = intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, "pkg.Factory.__new__"))
    engine.register_class(
        cls, ClassLayout(members=immutable_map_from_pairs((("__new__", _exact(factory)),)))
    )
    receiver = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "unknown", class_qualname="pkg.Factory")
    )

    def activate(
        hook: AtomId, owner: AtomId, exact: bool, phase: ConstructorPhase
    ) -> ProductLatticeVal:
        assert (hook, owner, exact, phase) == (factory, cls, True, "__new__")
        return _exact(receiver)

    result = engine.handle_class_call(cls, SITE, allocate=lambda _: NONE_ATOM_ID, activate=activate)
    assert result.v_exact.contains(receiver) and result.omega_open
    assert not engine.handle_class_call(
        cls, SITE, allocate=lambda _: NONE_ATOM_ID, activate=lambda *_: ProductLatticeVal.bottom()
    ).all_known_atoms()
