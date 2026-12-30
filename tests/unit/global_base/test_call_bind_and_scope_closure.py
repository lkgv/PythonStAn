"""Exercise M59 normal, exceptional and unresolved plans and closure evidence."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingErrorKind as Error,
    BindingPlan,
    BoundArgument,
    CallableTarget,
    CallArguments,
    CallBindingError,
    CallBindProcessor,
    ExpansionProof,
    KeywordExpansion,
    MethodBinding,
    OpenCallBinding,
    PartialBinding,
    ScopeCallerClosureTable,
    StarredArgument,
)
from pythonstan.tcb_core.global_base.constraint_builder import ConstraintKind, InclusionConstraint
from pythonstan.tcb_core.ir_nodes import ParamSigSpec
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.options import KeywordContextMode, PointerAnalysisOptions

SITE = StmtId(21)
SCOPE = ScopeId(7)
P = CallBindProcessor()
SIG = ParamSigSpec(("first",), ("second",), None, ("flag",), None, ())
NONE = BoundArgument(ProductLatticeVal.from_exact_atom(ids.NONE_ATOM_ID))
TRUE = BoundArgument(ProductLatticeVal.from_exact_atom(ids.TRUE_ATOM_ID))
FALSE = BoundArgument(ProductLatticeVal.from_exact_atom(ids.FALSE_ATOM_ID))
NORMAL = CallArguments((NONE, TRUE), (("flag", FALSE),))


def test_defaults_bound_receiver_and_empty_variadic_shapes() -> None:
    sig = ParamSigSpec(
        ("self", "first"),
        ("second",),
        "rest",
        ("flag",),
        "named",
        (("second", "definition_second"), ("flag", "definition_flag")),
    )
    origin = BoundArgument(TRUE.value, (ids.SlotId(31),))
    explicit = BoundArgument(FALSE.value, (ids.SlotId(32),))
    arguments = CallArguments(
        (NONE,),
        (("self", explicit), ("external", NONE)),
    )
    result = P.bind_call_arguments(
        sig,
        arguments,
        {"definition_second": origin, "definition_flag": explicit},
        bound_self=TRUE,
    )
    assert isinstance(result, BindingPlan)
    assert result.named == (
        ("self", TRUE),
        ("first", NONE),
        ("second", origin),
        ("flag", explicit),
    )
    assert result.varargs == ("rest", ())
    assert result.kwargs == ("named", (("self", explicit), ("external", NONE)))
    assert not result.has_open_args
    override = replace(arguments, keywords=(*arguments.keywords, ("second", NONE)))
    overridden = P.bind_call_arguments(
        sig, override, {"definition_flag": explicit}, bound_self=TRUE
    )
    assert isinstance(overridden, BindingPlan) and dict(overridden.named)["second"] == NONE


@pytest.mark.parametrize(
    ("arguments", "kind", "name"),
    (
        (CallArguments((NONE, TRUE, FALSE)), Error.TOO_MANY_POSITIONAL, None),
        (CallArguments((NONE, TRUE), (("first", TRUE),)), Error.POSITIONAL_ONLY_KEYWORD, "first"),
        (CallArguments((NONE, TRUE), (("extra", FALSE),)), Error.UNEXPECTED_KEYWORD, "extra"),
        (CallArguments((NONE, TRUE), (("second", FALSE),)), Error.DUPLICATE_ARGUMENT, "second"),
        (CallArguments((NONE, TRUE)), Error.MISSING_ARGUMENT, "flag"),
        (
            CallArguments((NONE,), (KeywordExpansion(((None, TRUE),)),)),
            Error.NON_STRING_KEYWORD,
            None,
        ),
        (
            CallArguments((NONE,), (("flag", TRUE), KeywordExpansion((("flag", FALSE),)))),
            Error.DUPLICATE_ARGUMENT,
            "flag",
        ),
    ),
)
def test_definite_errors_have_no_normal_parameter_plan(
    arguments: CallArguments, kind: Error, name: str | None
) -> None:
    assert P.bind_call_arguments(SIG, arguments, {}) == CallBindingError(kind, name)


def test_keyword_context_records_all_validated_keys_in_call_order() -> None:
    sig = replace(SIG, kwarg_name="rest")
    arguments = CallArguments(
        (NONE,),
        (("flag", FALSE), KeywordExpansion((("extra", TRUE), ("second", NONE)))),
    )
    enabled = P.bind_call_arguments(sig, arguments, {})
    disabled = CallBindProcessor(
        PointerAnalysisOptions(keyword_context_mode=KeywordContextMode.NONE)
    )
    ordinary = disabled.bind_call_arguments(sig, arguments, {})
    assert isinstance(enabled, BindingPlan) and isinstance(ordinary, BindingPlan)
    assert enabled.keyword_context_keys == ("flag", "extra", "second")
    assert enabled.kwargs == ("rest", (("extra", TRUE),))
    assert ordinary == replace(enabled, keyword_context_keys=())

    exact_arity = CallArguments((NONE,), (("flag", FALSE), ("second", NONE)))
    ordinary_arity = P.bind_call_arguments(SIG, exact_arity, {})
    assert isinstance(ordinary_arity, BindingPlan)
    assert ordinary_arity.keyword_context_keys == ()
    assert P.bind_call_arguments(sig, replace(arguments, keywords=(KeywordExpansion(),)), {}) == (
        OpenCallBinding("unproved_keyword_mapping")
    )


def test_unknown_unpack_and_definition_evidence_have_no_normal_plan() -> None:
    assert P.bind_call_arguments(SIG, CallArguments((StarredArgument(),)), {}) == (
        OpenCallBinding("unproved_starred_tuple")
    )
    assert P.bind_call_arguments(SIG, CallArguments((NONE,), (KeywordExpansion(),)), {}) == (
        OpenCallBinding("unproved_keyword_mapping")
    )
    sig = replace(SIG, default_init_vars=(("flag", "outer"),))
    assert P.bind_call_arguments(sig, CallArguments((NONE, TRUE)), {}) == (
        OpenCallBinding("missing_definition_time_default", "flag")
    )
    bottom = BoundArgument(ProductLatticeVal.bottom())
    plan = P.bind_call_arguments(SIG, CallArguments((bottom, TRUE), (("flag", FALSE),)), {})
    assert isinstance(plan, BindingPlan) and plan.has_open_args


def test_constraint_adapter_depends_on_exact_current_owner_and_shape_slots() -> None:
    table = ids.SessionInternTable()
    raw, splat, keys, direct = map(ids.SlotId, (11, 12, 13, 14))
    old_tuple = table.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, "old", SITE, "builtins.tuple")
    )
    old_map = table.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, "named", SITE, "builtins.dict")
    )
    replacement = table.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, "new", SITE, "builtins.tuple")
    )
    call = InclusionConstraint(
        ConstraintKind.CALL,
        SITE,
        SCOPE,
        None,
        None,
        pos_arg_slots=((raw, False), (splat, True)),
        kw_arg_slots=((None, keys), ("flag", direct)),
    )
    values = {
        raw: TRUE.value,
        splat: ProductLatticeVal.from_exact_atom(old_tuple),
        keys: ProductLatticeVal.from_exact_atom(old_map),
        direct: FALSE.value,
    }
    tuple_shape, mapping_shape = map(ids.SlotId, (15, 16))
    common = {old_tuple: ExpansionProof((NONE, TRUE, FALSE), (tuple_shape,))}
    mappings = {old_map: ExpansionProof((("first", FALSE), ("extra", TRUE)), (mapping_shape,))}
    sig = replace(SIG, vararg_name="pos", kwarg_name="kw")
    plan = P.bind_constraint_call(
        call, sig, values.__getitem__, {}, tuples=common, mappings=mappings
    )
    assert isinstance(plan, BindingPlan)
    assert plan.named == (
        ("first", BoundArgument(TRUE.value, (raw,))),
        ("second", NONE),
        ("flag", BoundArgument(FALSE.value, (direct,))),
    )
    assert plan.kwargs == ("kw", (("first", FALSE), ("extra", TRUE)))
    assert plan.varargs == ("pos", (TRUE, FALSE))
    assert plan.shape_producers == (splat, tuple_shape, keys, mapping_shape)
    assert plan.keyword_context_keys == ("first", "extra", "flag")
    empty_plan = P.bind_constraint_call(
        call,
        replace(sig, default_init_vars=(("second", "outer"),)),
        values.__getitem__,
        {"outer": NONE},
        tuples={old_tuple: ExpansionProof((), (tuple_shape,))},
        mappings={old_map: ExpansionProof((), (mapping_shape,))},
    )
    assert isinstance(empty_plan, BindingPlan) and empty_plan.shape_producers == (
        splat,
        tuple_shape,
        keys,
        mapping_shape,
    )
    assert empty_plan.varargs == ("pos", ()) and empty_plan.kwargs == ("kw", ())

    values[splat] = ProductLatticeVal.from_exact_atom(replacement)
    assert isinstance(
        P.bind_constraint_call(call, sig, values.__getitem__, {}, tuples=common, mappings=mappings),
        OpenCallBinding,
    )
    heuristic = ProductLatticeVal(v_heur=ProductLatticeVal.from_exact_atom(old_tuple).v_exact)
    values[splat] = heuristic
    assert isinstance(
        P.bind_constraint_call(call, sig, values.__getitem__, {}, tuples=common, mappings=mappings),
        OpenCallBinding,
    )
    changed = replace(call, kind=ConstraintKind.BASE_FACT)
    assert P.bind_constraint_call(changed, sig, values.__getitem__, {}) == (
        OpenCallBinding("constraint_is_not_a_call")
    )


def test_partial_can_override_captured_keyword_but_actual_duplicates_fail() -> None:
    table = ids.SessionInternTable()
    target = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "target"))
    inner = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.PARTIAL_CALLABLE, "inner"))
    outer = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.PARTIAL_CALLABLE, "outer"))
    partials = {
        inner: PartialBinding(target, (TRUE,), (("flag", TRUE), ("extra", TRUE))),
        outer: PartialBinding(inner, (NONE,), (("flag", NONE),)),
    }
    arguments = CallArguments((FALSE,), (("flag", FALSE), ("later", NONE)))
    resolved = P.resolve_callable_target(
        outer, arguments, table, partials=partials, methods={}, wraps={}
    )
    assert isinstance(resolved, CallableTarget) and resolved.target == target
    assert resolved.arguments.positional == (TRUE, NONE, FALSE)
    assert resolved.arguments.keywords == (("flag", FALSE), ("extra", TRUE), ("later", NONE))
    duplicate = CallArguments(keywords=(("flag", TRUE), KeywordExpansion((("flag", FALSE),))))
    assert P.resolve_callable_target(
        outer, duplicate, table, partials=partials, methods={}, wraps={}
    ) == CallBindingError(Error.DUPLICATE_ARGUMENT, "flag")
    assert P.resolve_callable_target(
        outer, CallArguments(), table, partials={outer: PartialBinding(outer)}, methods={}, wraps={}
    ) == OpenCallBinding("cyclic_partial_payload")
    assert P.resolve_callable_target(
        outer, CallArguments(), table, partials={}, methods={}, wraps={}
    ) == OpenCallBinding("missing_partial_payload")


def test_callable_method_binding_respects_descriptor_receiver_proof() -> None:
    table = ids.SessionInternTable()
    function = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "call_impl"))
    original = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "original"))
    instance = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "receiver"))
    bound = table.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.BOUND_METHOD, "call_impl", receiver_atom=instance)
    )
    for atom in (bound, instance):
        result = P.resolve_callable_target(
            atom,
            NORMAL,
            table,
            partials={},
            methods={atom: MethodBinding(function, instance)},
            wraps={function: original},
        )
        assert result == CallableTarget(
            function, NORMAL, BoundArgument(ProductLatticeVal.from_exact_atom(instance)), original
        )
    static = P.resolve_callable_target(
        instance,
        NORMAL,
        table,
        partials={},
        methods={instance: MethodBinding(function, None)},
        wraps={},
    )
    assert static == CallableTarget(function, NORMAL)
    for atom, method, reason in (
        (bound, MethodBinding(function, None), "unproved_bound_receiver"),
        (bound, MethodBinding(function, original), "unproved_bound_receiver"),
        (instance, MethodBinding(instance, None), "unproved_method_body"),
    ):
        assert P.resolve_callable_target(
            atom, NORMAL, table, partials={}, methods={atom: method}, wraps={}
        ) == OpenCallBinding(reason)
    assert P.resolve_callable_target(
        instance, NORMAL, table, partials={}, methods={}, wraps={}
    ) == (OpenCallBinding("unresolved_callable_target"))


def test_caller_scope_evidence_and_escape_remain_target_specific() -> None:
    closures = ScopeCallerClosureTable()
    private, external, uncertain = map(ScopeId, (1, 2, 3))
    assert all(not closures.is_scope_callers_closed(s) for s in (private, external, uncertain))
    for scope in (private, external):
        assert closures.record_resolved_call_edge(
            SCOPE, SITE, scope, has_open_args=True, callee_closed_exact=True
        )
        assert closures.is_scope_callers_closed(scope)
        assert not closures.record_resolved_call_edge(
            SCOPE, SITE, scope, has_open_args=False, callee_closed_exact=True
        )
    closures.record_resolved_call_edge(SCOPE, SITE, uncertain, has_open_args=False)
    assert not closures.is_scope_callers_closed(uncertain)
    table = ids.SessionInternTable()
    callback = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "external"))
    owner = table.intern_atom(
        ids.AtomDescriptor(ids.AtomKind.INSTANCE, "nested_tuple", class_qualname="builtins.tuple")
    )
    graph = {owner: (callback,), callback: (owner,)}
    assert closures.mark_external_escape(
        (owner,), lambda atom: graph.get(atom, ()), table, {callback: external}.get
    ) == (external,)
    assert not closures.is_scope_callers_closed(external) and closures.is_scope_callers_closed(
        private
    )
    assert not closures.mark_scope_escaped_or_open_callee(external)
    closures.record_resolved_call_edge(
        SCOPE, StmtId(22), private, has_open_args=False, callee_closed_exact=False
    )
    assert not closures.is_scope_callers_closed(private)
