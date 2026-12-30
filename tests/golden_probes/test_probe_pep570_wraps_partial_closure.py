"""Check M59 plans against native parameter, wrapper and closure controls."""

from __future__ import annotations

import ast
import subprocess
import sys
from functools import partial, wraps
from textwrap import dedent

import pytest

from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    BoundArgument,
    CallableTarget,
    CallArguments,
    CallBindProcessor,
    KeywordExpansion,
    PartialBinding,
    ScopeCallerClosureTable,
    StarredArgument,
)
from pythonstan.tcb_core.global_base.constraint_builder import (
    ConservativeConstraintBuilder,
    ConstraintKind,
)
from pythonstan.tcb_core.ir_nodes import IRCallStmt, ParamSigSpec
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import (
    ConstantQuotientNormalizer,
    ProductLatticeVal,
)


def _exact(atom: ids.AtomId) -> BoundArgument:
    return BoundArgument(ProductLatticeVal.from_exact_atom(atom))


def test_definition_time_default_uses_the_lowered_outer_temporary() -> None:
    source = dedent("""
        created = []
        class DefaultHandler:
            def __init__(self):
                created.append(1)
            def go(self):
                return "DefaultHandler.go"
        def run(h=DefaultHandler()):
            return h.go()
        print(run(), run(), len(created))
    """)
    native = subprocess.run(
        [sys.executable, "-c", source], check=True, capture_output=True, text=True
    )
    assert native.stdout.strip() == "DefaultHandler.go DefaultHandler.go 1"
    tree = ast.parse(source)
    units, graphs = IRAndCFGBuilder().build_module("probe.py", "probe", source, tree)
    function = next(unit for unit in units if unit.qualname == "probe.run")
    assert function.param_sig is not None and function.parent_scope_id == units[0].scope_id
    ((name, temporary),) = function.param_sig.default_init_vars
    assert name == "h"
    table = ids.SessionInternTable()
    index = ProjectSymbolIndex()
    index.register_module_units(units, graphs, table, module_trees={units[0].scope_id: tree})
    index.finalize_reexports()
    constraints = ConservativeConstraintBuilder().build_project_constraints(
        units, index, table, ConstantQuotientNormalizer(table)
    )
    site = next(
        stmt.stmt_id
        for stmt in units[0].stmts
        if isinstance(stmt, IRCallStmt) and stmt.func_var == "run"
    )
    call = next(
        item for item in constraints if item.kind is ConstraintKind.CALL and item.stmt_id == site
    )
    outer = table.intern_slot(ids.make_var_slot_desc(units[0].scope_id, temporary))
    handler = table.intern_atom(
        ids.AtomDescriptor(
            ids.AtomKind.INSTANCE, "probe.DefaultHandler", class_qualname="probe.DefaultHandler"
        )
    )
    written = BoundArgument(_exact(handler).value, (outer,))
    plan = CallBindProcessor().bind_constraint_call(
        call, function.param_sig, lambda _: ProductLatticeVal.bottom(), {temporary: written}
    )
    assert isinstance(plan, BindingPlan) and not plan.has_open_args
    assert plan.named == (("h", written),)
    assert table.get_slot(plan.named[0][1].producers[0]).owner_id == units[0].scope_id


def test_pep570_keyword_shadow_preserves_positional_binding_and_order() -> None:
    def native(name: str, /, number: int, *rest: int, flag: bool, **other: str) -> object:
        return (name, number, rest, flag, tuple(other.items()))

    def actual() -> object:
        # Runtime binding permits a positional-only spelling to reappear in **kwargs.
        return native("position", 2, *(3, 4), flag=True, **{"name": "shadow", "tail": "value"})

    observed = actual()
    lookups: dict[int, str | int | bool] = {}
    table = ids.SessionInternTable()

    def lift(value: str | int | bool) -> BoundArgument:
        atom = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, repr(value)))
        lookups[atom] = value
        return _exact(atom)

    def unwrap(value: BoundArgument) -> str | int | bool:
        assert value.value.is_closed_exact() and len(value.value.v_exact) == 1
        return lookups[next(iter(value.value.v_exact))]

    sig = ParamSigSpec(("name",), ("number",), "rest", ("flag",), "other", ())
    args = CallArguments(
        (lift("position"), lift(2), StarredArgument((lift(3), lift(4)))),
        (
            ("flag", lift(True)),
            KeywordExpansion((("name", lift("shadow")), ("tail", lift("value")))),
        ),
    )
    plan = CallBindProcessor().bind_call_arguments(sig, args, {})
    assert isinstance(plan, BindingPlan) and plan.varargs is not None and plan.kwargs is not None
    named = dict(plan.named)
    runtime_plan = (
        unwrap(named["name"]),
        unwrap(named["number"]),
        tuple(map(unwrap, plan.varargs[1])),
        unwrap(named["flag"]),
        tuple((key, unwrap(value)) for key, value in plan.kwargs[1]),
    )
    assert runtime_plan == observed


def test_partial_and_wraps_preserve_entry_body_and_bound_payload() -> None:
    observed = []

    class Handler:
        def go(self) -> str:
            return "Handler.go"

    def original(handler: Handler, *, mode: str = "default") -> str:
        observed.append("original")
        return handler.go() + mode

    @wraps(original)
    def wrapper(handler: Handler, *, mode: str = "default") -> str:
        observed.append("wrapper")
        return original(handler, mode=mode)

    binding = partial(wrapper, Handler(), mode="captured")
    assert binding(mode="override") == "Handler.gooverride" and observed == ["wrapper", "original"]

    table = ids.SessionInternTable()
    original_atom = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "original"))
    wrapper_atom = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "wrapper"))
    partial_atom = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.PARTIAL_CALLABLE, "binding"))
    handler_atom = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.INSTANCE, "Handler"))
    captured = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_STR, "'captured'"))
    override = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_STR, "'override'"))
    binder = CallBindProcessor()
    target = binder.resolve_callable_target(
        partial_atom,
        CallArguments(keywords=(("mode", _exact(override)),)),
        table,
        partials={
            partial_atom: PartialBinding(
                wrapper_atom, (_exact(handler_atom),), (("mode", _exact(captured)),)
            )
        },
        methods={},
        wraps={wrapper_atom: original_atom},
    )
    assert isinstance(target, CallableTarget)
    assert target.target == wrapper_atom and target.wrapped_metadata == original_atom
    sig = ParamSigSpec((), ("handler",), None, ("mode",), None, ())
    plan = binder.bind_call_arguments(sig, target.arguments, {})
    assert isinstance(plan, BindingPlan) and not plan.has_open_args
    assert plan.named == (("handler", _exact(handler_atom)), ("mode", _exact(override)))


def test_independent_scope_closure_with_known_callback_exposure() -> None:
    callbacks = []

    def private() -> str:
        return "tracked"

    def external() -> str:
        return "escaped"

    callbacks.append(external)
    assert private() == "tracked" and callbacks[0]() == "escaped"
    coverage = ScopeCallerClosureTable()
    private_scope, external_scope, caller = map(ScopeId, (1, 2, 3))
    coverage.record_resolved_call_edge(
        caller, StmtId(4), private_scope, has_open_args=False, callee_closed_exact=True
    )
    coverage.mark_scope_escaped_or_open_callee(external_scope)
    assert coverage.is_scope_callers_closed(private_scope)
    assert not coverage.is_scope_callers_closed(external_scope)


def test_wraps_metadata_does_not_bypass_a_nonforwarding_wrapper() -> None:
    def original() -> str:
        pytest.fail("the wrapper body never invokes the original")

    @wraps(original)
    def wrapper() -> str:
        return "wrapper result"

    assert wrapper() == "wrapper result"
    table = ids.SessionInternTable()
    direct = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "wrapper"))
    copied = table.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, "original"))
    resolved = CallBindProcessor().resolve_callable_target(
        direct, CallArguments(), table, partials={}, methods={}, wraps={direct: copied}
    )
    assert resolved == CallableTarget(direct, CallArguments(), wrapped_metadata=copied)
