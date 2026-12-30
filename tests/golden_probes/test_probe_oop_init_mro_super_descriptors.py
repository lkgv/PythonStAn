"""Compare processor-level super and descriptor bindings with native Python."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import MethodType

import pytest

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.global_base.oop_mro_processor import (
    ClassLayout,
    ConstructorPhase,
    DescriptorBinding,
    FieldEvidence,
    OOPMROProcessor,
    compute_c3_mro,
)
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    ROOT_CTX_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    SessionInternTable,
    SlotId,
    SlotKind,
)
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)
from pythonstan.tcb_core.options import ContextPolicyKind, PointerAnalysisOptions
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator
from pythonstan.utils.immutable_map import immutable_map_from_pairs


class _Custom:
    def __get__(self, receiver: object | None, owner: type[object]) -> int:
        return 800 if receiver is not None else 700


class _A:
    custom = _Custom()

    def work(self) -> tuple[str, ...]:
        return ("A",)

    @classmethod
    def identify(cls) -> str:
        return cls.__name__

    @staticmethod
    def helper() -> int:
        return 23

    @property
    def value(self) -> int:
        return 47


class _B(_A):
    def work(self) -> tuple[str, ...]:
        return ("B", *super().work())


class _C(_A):
    def work(self) -> tuple[str, ...]:
        return ("C", *super().work())


class _D(_B, _C):
    def work(self) -> tuple[str, ...]:
        return ("D", *super().work())


class _GetResults:
    def __init__(self, values: dict[tuple[AtomId, ...], AtomId]) -> None:
        self.values = values
        self.calls: list[tuple[AtomId, tuple[AtomId, ...], StmtId]] = []

    def read_field(self, receiver: AtomId, name: str, site: StmtId) -> FieldEvidence:
        raise AssertionError(("Super must bypass instance field inspection", receiver, name, site))

    def invoke(self, function: AtomId, args: tuple[AtomId, ...], site: StmtId) -> ProductLatticeVal:
        self.calls.append((function, args, site))
        return ProductLatticeVal.from_exact_atom(self.values[args])


def _only(value: ProductLatticeVal) -> AtomId:
    assert value.is_closed_exact() and len(value.v_exact) == 1
    return AtomId(next(iter(value.v_exact)))


@dataclass(frozen=True, slots=True)
class _Probe:
    intern: SessionInternTable
    processor: OOPMROProcessor
    receiver: AtomId
    classes: dict[type, AtomId]
    methods: dict[type, AtomId]


def _prepare_class_facts() -> _Probe:
    intern = SessionInternTable()
    engine = OOPMROProcessor(intern, ConstantQuotientNormalizer(intern))
    known: tuple[type, ...] = (object, _A, _B, _C, _D)
    classes = {
        cls: intern.intern_atom(AtomDescriptor(AtomKind.CLASS, cls.__qualname__)) for cls in known
    }
    graph = {classes[cls]: tuple(classes[parent] for parent in cls.__bases__) for cls in known}
    methods: dict[type, AtomId] = {
        cls: intern.intern_atom(AtomDescriptor(AtomKind.FUNCTION, f"{cls.__qualname__}.work"))
        for cls in (_A, _B, _C, _D)
    }
    for cls, atom in classes.items():
        members = (
            (("work", ProductLatticeVal.from_exact_atom(methods[cls])),) if cls in methods else ()
        )
        engine.register_class(atom, ClassLayout(graph[atom], immutable_map_from_pairs(members)))
    assert compute_c3_mro(classes[_D], graph) == (tuple(classes[cls] for cls in _D.__mro__), False)
    receiver = intern.intern_atom(
        AtomDescriptor(AtomKind.INSTANCE, "d", class_qualname=_D.__qualname__)
    )
    engine.register_receiver(receiver, classes[_D])
    return _Probe(intern, engine, receiver, classes, methods)


def test_native_cooperative_diamond_and_overridden_suffix() -> None:
    native = _D()
    assert native.work() == ("D", "B", "C", "A")
    native.__dict__["work"] = lambda: ("instance override",)
    assert native.work() == ("instance override",)
    probe = _prepare_class_facts()
    solver = _GetResults({})
    native_proxy: Callable[[type, object], object] = super
    member_name = "work"
    steps: tuple[tuple[type, type], ...] = ((_D, _B), (_B, _C), (_C, _A))
    for defining, resolved in steps:
        native_method = getattr(native_proxy(defining, native), member_name)
        assert isinstance(native_method, MethodType)
        assert native_method.__self__ is native and native_method.__func__ is getattr(
            resolved, member_name
        )
        result = probe.processor.resolve_super_proxy(
            probe.classes[defining], ProductLatticeVal.from_exact_atom(probe.receiver), probe.intern
        )
        found = probe.processor.resolve_attr_load(_only(result), member_name, StmtId(18), solver)
        bound = probe.intern.get_atom(_only(found))
        assert bound.kind is AtomKind.BOUND_METHOD and bound.receiver_atom == probe.receiver
        assert bound.qualname == probe.intern.get_atom(probe.methods[resolved]).qualname
    assert not solver.calls


def test_native_class_static_property_and_custom_descriptor_bindings() -> None:
    probe = _prepare_class_facts()
    intern, engine, receiver = probe.intern, probe.processor, probe.receiver
    make, exact = intern.intern_atom, ProductLatticeVal.from_exact_atom
    cm = make(AtomDescriptor(AtomKind.CLASSMETHOD_DESC, "A.identify"))
    sm = make(AtomDescriptor(AtomKind.STATICMETHOD_DESC, "A.helper"))
    prop = make(AtomDescriptor(AtomKind.PROPERTY_DESC, "A.value"))
    custom = make(AtomDescriptor(AtomKind.INSTANCE, "A.custom"))
    cm_fn = make(AtomDescriptor(AtomKind.FUNCTION, "A.identify.func"))
    sm_fn = make(AtomDescriptor(AtomKind.FUNCTION, "A.helper.func"))
    getter = make(AtomDescriptor(AtomKind.FUNCTION, "A.value.fget"))
    custom_get = make(AtomDescriptor(AtomKind.FUNCTION, "Custom.__get__"))
    engine.register_descriptor(cm, DescriptorBinding(function=cm_fn))
    engine.register_descriptor(sm, DescriptorBinding(function=sm_fn))
    engine.register_descriptor(prop, DescriptorBinding(getter=getter))
    engine.register_descriptor(custom, DescriptorBinding(getter=custom_get))
    members = {"identify": cm, "helper": sm, "value": prop, "custom": custom}
    table = immutable_map_from_pairs((name, exact(atom)) for name, atom in members.items())
    engine.register_class(probe.classes[_A], ClassLayout((probe.classes[object],), table))
    prop_result = make(AtomDescriptor(AtomKind.CONST_INT, "47", const_val=47))
    custom_bound = make(AtomDescriptor(AtomKind.CONST_INT, "800", const_val=800))
    custom_unbound = make(AtomDescriptor(AtomKind.CONST_INT, "700", const_val=700))
    dynamic_cls = probe.classes[_D]
    bound_get, unbound_get = (custom, receiver, dynamic_cls), (custom, NONE_ATOM_ID, dynamic_cls)
    solver = _GetResults(
        {(receiver,): prop_result, bound_get: custom_bound, unbound_get: custom_unbound}
    )
    site = StmtId(18)
    d = _D()
    d.__dict__["value"] = -1
    bound = _only(engine.resolve_super_proxy(dynamic_cls, exact(receiver), intern))
    unbound = _only(engine.resolve_super_proxy(dynamic_cls, exact(dynamic_cls), intern))
    native_method = super(_D, d).identify
    assert isinstance(native_method, MethodType) and native_method.__self__ is _D
    modeled = intern.get_atom(_only(engine.resolve_attr_load(bound, "identify", site, solver)))
    assert (
        modeled.receiver_atom == dynamic_cls and modeled.qualname == intern.get_atom(cm_fn).qualname
    )
    assert super(_D, d).helper() == 23
    assert engine.resolve_attr_load(bound, "helper", site, solver) == exact(sm_fn)
    assert d.value == super(_D, d).value == 47
    assert engine.resolve_attr_load(bound, "value", site, solver) == exact(prop_result)
    assert super(_D, _D).value is _A.__dict__["value"]
    assert engine.resolve_attr_load(unbound, "value", site, solver) == exact(prop)
    assert super(_D, d).custom == 800 and super(_D, _D).custom == 700
    assert engine.resolve_attr_load(bound, "custom", site, solver) == exact(custom_bound)
    assert engine.resolve_attr_load(unbound, "custom", site, solver) == exact(custom_unbound)
    assert solver.calls == [
        (getter, (receiver,), site),
        (custom_get, bound_get, site),
        (custom_get, unbound_get, site),
    ]


class _ConstructorProbe:
    """Supply real Python hook returns through the solver callback boundary."""

    def __init__(self, types: tuple[type, ...], args: tuple[object, ...] = ()) -> None:
        self.intern = SessionInternTable()
        self.processor = OOPMROProcessor(self.intern, ConstantQuotientNormalizer(self.intern))
        self.classes = {
            kind: self.intern.intern_atom(AtomDescriptor(AtomKind.CLASS, kind.__qualname__))
            for kind in (object, *types)
        }
        self.args = args
        self.objects: dict[AtomId, object] = {name: kind for kind, name in self.classes.items()}
        self.hooks: dict[AtomId, Callable[..., object]] = {}
        self.activations: list[tuple[str, AtomId, bool, ConstructorPhase]] = []
        for kind, name in self.classes.items():
            if kind is object:
                self.processor.register_class(name, ClassLayout())
                continue
            members = self._members(kind)
            self.processor.register_class(
                name,
                ClassLayout(
                    tuple(self.classes[base] for base in kind.__bases__),
                    immutable_map_from_pairs(members.items()),
                    default_metaclass=type(kind) is type,
                ),
            )

    def _members(self, kind: type) -> dict[str, ProductLatticeVal]:
        members = {}
        for name in ("__new__", "__init__"):
            member = kind.__dict__.get(name)
            if isinstance(member, staticmethod):
                member = member.__func__
            if callable(member):
                desc = AtomDescriptor(AtomKind.FUNCTION, f"{kind.__qualname__}.{name}")
                aid = self.intern.intern_atom(desc)
                self.hooks[aid] = member
                members[name] = ProductLatticeVal.from_exact_atom(aid)
        return members

    def atomize(self, obj: object) -> AtomId:
        if obj is None:
            return NONE_ATOM_ID
        for known, actual in self.objects.items():
            if actual is obj:
                return known
        kind = type(obj)
        desc = AtomDescriptor(
            AtomKind.INSTANCE, str(len(self.objects)), class_qualname=kind.__qualname__
        )
        aid = self.intern.intern_atom(desc)
        self.objects[aid] = obj
        self.processor.register_receiver(aid, self.classes.get(kind))
        return aid

    def allocate(self, cls: AtomId) -> AtomId:
        kind = self.objects[cls]
        assert isinstance(kind, type)
        return self.atomize(object.__new__(kind))

    def activate(
        self, hook: AtomId, receiver: AtomId, exact: bool, phase: ConstructorPhase
    ) -> ProductLatticeVal:
        self.activations.append(
            (self.intern.get_atom(hook).qualname.rsplit(".", 2)[-2], receiver, exact, phase)
        )
        returned = self.hooks[hook](self.objects[receiver], *self.args)
        return ProductLatticeVal.from_exact_atom(self.atomize(returned))

    def construct(self, kind: type) -> ProductLatticeVal:
        return self.processor.handle_class_call(
            self.classes[kind],
            StmtId(55),
            allocate=self.allocate,
            activate=self.activate,
            arguments_empty=not self.args,
        )


def test_constructor_c3_binds_handler_into_the_actual_new_instance() -> None:
    class Handler:
        def ping(self) -> str:
            return "native callback"

    class Base:
        def __init__(self, handler: Handler) -> None:
            raise AssertionError(handler)

    class Left(Base):
        pass

    class Right(Base):
        def __init__(self, handler: Handler) -> None:
            self.handler = handler

    class Service(Left, Right):
        def run(self) -> str:
            return self.handler.ping()

    handler = Handler()
    native = Service(handler)
    analysis = _ConstructorProbe((Base, Left, Right, Service), (handler,))
    created = _only(analysis.construct(Service))
    simulated = analysis.objects[created]
    assert isinstance(simulated, Service)
    assert simulated is not native and simulated.run() == native.run() == "native callback"
    assert analysis.activations == [("Right", created, True, "__init__")]


@pytest.mark.parametrize("depth", [0, 1, 2])
def test_factory_heap_projection_in_global_stage(tmp_path: Path, depth: int) -> None:
    (tmp_path / "factory.py").write_text(
        "class Plain:\n    pass\n\n"
        "def _make():\n    return Plain()\n\n"
        "first = _make()\nsecond = _make()\n"
    )
    output = DemandDrivenOrchestrator().run_project(
        str(tmp_path),
        enable_local_refine=False,
        pointer_opts=PointerAnalysisOptions(
            context_policy=ContextPolicyKind.CALL_1, heap_context_depth=depth
        ),
    )
    assert not output.syntax_residuals
    instances = {}
    for sid in map(SlotId, range(output.intern.slot_count())):
        slot = output.intern.get_slot(sid)
        if slot.kind is SlotKind.VAR and slot.key_label in {"first", "second"}:
            value = output.pt_solver.get_slot_val(sid)
            (atom,) = value.v_exact
            desc = output.intern.get_atom(AtomId(atom))
            assert desc.kind is AtomKind.INSTANCE and desc.class_qualname == "factory.Plain"
            instances[slot.key_label] = desc
    first, second = instances["first"], instances["second"]
    assert first.alloc_stmt_id is not None and first.alloc_stmt_id == second.alloc_stmt_id
    if depth == 0:
        assert first.heap_context_id == second.heap_context_id == ROOT_CTX_ID
    else:
        assert len({ROOT_CTX_ID, first.heap_context_id, second.heap_context_id}) == 3


@pytest.mark.parametrize("foreign", [True, False])
def test_constructor_initializes_subtype_and_leaves_foreign_new_result_alone(foreign: bool) -> None:
    class Foreign:
        pass

    foreign_object = Foreign()

    class Factory:
        def __init__(self, select_foreign: bool) -> None:
            raise AssertionError(select_foreign)

    class Actual(Factory):
        def __init__(self, select_foreign: bool) -> None:
            self.checked = not select_foreign

    def allocate(cls: type[Factory], select_foreign: bool) -> object:
        return foreign_object if select_foreign else object.__new__(Actual)

    hook = "__new__"
    setattr(Factory, hook, staticmethod(allocate))
    native: object = Factory(foreign)
    analysis = _ConstructorProbe((Foreign, Factory, Actual), (foreign,))
    result = _only(analysis.construct(Factory))
    assert analysis.activations[0] == ("Factory", analysis.classes[Factory], True, "__new__")
    if foreign:
        assert native is analysis.objects[result] is foreign_object
        assert len(analysis.activations) == 1
    else:
        simulated = analysis.objects[result]
        assert isinstance(native, Actual) and isinstance(simulated, Actual)
        assert native.checked is simulated.checked is True
        assert analysis.activations[1:] == [("Actual", result, True, "__init__")]


def test_constructor_preserves_dynamic_metaclass_boundary_and_non_none_init_failure() -> None:
    class Meta(type):
        def __call__(cls) -> int:
            return 13

    class Dynamic(metaclass=Meta):
        pass

    class Invalid:
        pass

    def invalid_init(receiver: Invalid) -> int:
        return 13

    hook = "__init__"
    setattr(Invalid, hook, invalid_init)
    with pytest.raises(TypeError, match="should return None"):
        Invalid()
    analysis = _ConstructorProbe((Dynamic, Invalid))
    native_dynamic: Callable[[], object] = Dynamic
    assert native_dynamic() == 13
    result = analysis.construct(Dynamic)
    assert result.omega_open and not result.all_known_atoms() and not analysis.activations
    assert analysis.construct(Invalid) == ProductLatticeVal.bottom()
    assert len(analysis.activations) == 1


@pytest.mark.parametrize("shadow", [False, True])
def test_constructor_distinguishes_trusted_property_layout_from_shadowed_namespace(
    shadow: bool,
) -> None:
    def shadow_property(method: Callable[..., object]) -> str:
        return "not a builtin descriptor"

    decorator: Callable[[Callable[..., object]], object] = shadow_property if shadow else property

    class Resource:
        @decorator
        def prop(self) -> str:
            return "native descriptor"

        def __init__(self) -> None:
            self.ready = True

    native = Resource()
    analysis = _ConstructorProbe((Resource,))
    cls = analysis.classes[Resource]
    (initializer,) = analysis.hooks
    property_description = AtomDescriptor(AtomKind.PROPERTY_DESC, f"{Resource.__qualname__}.prop")
    property_atom = analysis.intern.intern_atom(property_description)
    exact = ProductLatticeVal.from_exact_atom
    members = immutable_map_from_pairs(
        (("__init__", exact(initializer)), ("prop", exact(property_atom)))
    )
    analysis.processor.register_class(
        cls, ClassLayout((analysis.classes[object],), members, namespace_open=shadow)
    )
    result = analysis.construct(Resource)
    if shadow:
        assert native.prop == "not a builtin descriptor"
        assert result.omega_open and not analysis.activations
    else:
        assert native.prop == "native descriptor"
        receiver = _only(result)
        created = analysis.objects[receiver]
        assert isinstance(created, Resource) and created.ready
        assert analysis.activations == [("Resource", receiver, True, "__init__")]
