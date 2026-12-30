"""Verify the M19 constraint producer and its existing solver consumer."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import get_args

import pytest
from tests.fixtures.contract_mocks import StubSymbolIndexView, StubTamperIndexView

from pythonstan.frontend.entry_discovery import discover_entry_roots
from pythonstan.frontend.ir_cfg_builder import IRAndCFGBuilder
from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.frontend.tac_lowering import TACLoweringPass
from pythonstan.graph.cfg_model import BlockId, ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.global_base.constraint_builder import (
    ConservativeConstraintBuilder,
    ConstraintKind,
    InclusionConstraint,
    build_module_constraints,
    encode_tuple_index_key,
)
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ConstantQuotientNormalizer
from pythonstan.tcb_core.options import (
    ContainerSensitivityMode,
    EntryPointDiscoveryMode,
    PointerAnalysisOptions,
)

SITE = StmtId(1), SourceSpan("entry.py", 1, 0)
_DEFAULT_POINTER_OPTIONS = PointerAnalysisOptions()


def _statements() -> tuple[ir.IRStmt, ...]:
    return (
        ir.IRAssignConst(*SITE, "dest", ir.LiteralKind.INT, 5),
        ir.IRCopyVar(*SITE, "dest", "source"),
        ir.IRAllocObj(*SITE, "dest", "tuple", ("item",)),
        ir.IRLoadAttr(*SITE, "dest", "obj", "attr"),
        ir.IRStoreAttr(*SITE, "obj", "attr", "source"),
        ir.IRLoadSubscr(*SITE, "dest", "obj", "index"),
        ir.IRStoreSubscr(*SITE, "obj", "index", "source"),
        ir.IRReturnStmt(*SITE, "source"),
        ir.IRYieldStmt(*SITE, "dest", "source"),
        ir.IRRaiseStmt(*SITE, "source"),
        ir.IRJumpCond(*SITE, "condition", "truth", ("condition",), BlockId(2), BlockId(3)),
        ir.IRGoto(*SITE, BlockId(2)),
        ir.IRCatchExc(*SITE, "dest", ("BaseException",)),
        ir.IRCallStmt(*SITE, "dest", "fn", (), ()),
        ir.IRFuncDef(*SITE, "dest", ScopeId(2), False),
        ir.IRClassDef(*SITE, "dest", ScopeId(2), (), None),
        ir.IRImportStmt(*SITE, "dest", "unknown", None, 0),
        ops.IRBinOp(*SITE, "dest", ops.BinOpKind.ADD, "a", "b"),
        ops.IRUnaryOp(*SITE, "dest", ops.UnaryOpKind.UADD, "a"),
        ops.IRAugAssign(*SITE, "dest", ops.BinOpKind.ADD, "a", "b"),
        ops.IRUnpackSeq(*SITE, ("first",), "rest", ("last",), "a"),
        ops.IRWithEnter(*SITE, "a", "dest"),
        ops.IRWithExit(*SITE, "a", None),
        ops.IRSuperResolve(*SITE, "dest", "klass", "self"),
        ops.IRYieldFromStmt(*SITE, "dest", "sub"),
    )


def test_fixture_covers_the_actual_ir_union() -> None:
    def leaves(union: object) -> set[object]:
        args = get_args(union)
        return set().union(*(leaves(option) for option in args)) if args else {union}

    assert len(_statements()) == 25
    assert {type(stmt) for stmt in _statements()} == leaves(ir.IRStmt)


def test_generator_allocation_emits_deferred_scope_on_its_call_constraint() -> None:
    source = "def build(items): return (item for item in items)"
    tree = ast.parse(source)
    lowered = TACLoweringPass().lower_module(tree)
    (_, host, generator), _ = IRAndCFGBuilder().build_module("entry.py", "entry", source, lowered)
    intern = ids.SessionInternTable()
    emitted = build_module_constraints(
        host, StubSymbolIndexView(), intern, ConstantQuotientNormalizer(intern)
    )
    (fact,) = [item for item in emitted if item.generator_body is not None]
    assert (fact.kind, fact.scope_id, fact.generator_body) == (
        ConstraintKind.CALL,
        host.scope_id,
        generator.scope_id,
    )
    ((iterator, starred),) = fact.pos_arg_slots
    assert not starred and intern.get_slot(iterator).kind is ids.SlotKind.VAR
    assert fact.dst_slot == fact.anchor_slot


@pytest.mark.parametrize("stmt", _statements(), ids=lambda stmt: type(stmt).__name__)
def test_each_statement_routes_to_real_constraints_or_cfg(stmt: ir.IRStmt) -> None:
    scope = ir.IRScopeUnit(
        ScopeId(0),
        None,
        ir.ScopeKind.MODULE,
        "entry",
        "entry",
        "entry.py",
        None,
        (stmt,),
        frozenset(),
        frozenset(),
        (),
        (),
    )
    intern = ids.SessionInternTable()
    emitted = build_module_constraints(
        scope, StubSymbolIndexView(), intern, ConstantQuotientNormalizer(intern)
    )
    if isinstance(stmt, ir.IRGoto | ir.IRJumpCond | ir.IRRaiseStmt):
        assert emitted == []
        return
    assert emitted and all(item.stmt_id == stmt.stmt_id for item in emitted)
    if isinstance(stmt, ops.IROpStmt):
        effect = intern.intern_slot(ids.make_call_target_slot_desc(stmt.stmt_id))
        assert any(item.kind is ConstraintKind.CALL and item.src_slot == effect for item in emitted)
        assert any(
            item.dst_slot == effect and item.base_val is not None and item.base_val.omega_open
            for item in emitted
        )
        for name in ir.stmt_write_vars(stmt):
            target = intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, name))
            assert any(
                item.dst_slot == target and item.base_val is not None and item.base_val.omega_open
                for item in emitted
            )


@dataclass(frozen=True)
class _Project:
    intern: ids.SessionInternTable
    units: tuple[ir.IRScopeUnit, ...]
    solver: IncrementalPointsToSolver
    constraints: tuple[InclusionConstraint, ...]


def _run(
    sources: dict[str, str],
    *,
    typed_context_protocol: bool = False,
    entry_mode: EntryPointDiscoveryMode | None = None,
    authenticate_source: bool = False,
    pointer_opts: PointerAnalysisOptions = _DEFAULT_POINTER_OPTIONS,
) -> _Project:
    index = ProjectSymbolIndex()
    intern = ids.SessionInternTable()
    norm = ConstantQuotientNormalizer(intern)
    builder = IRAndCFGBuilder(typed_context_protocol=typed_context_protocol)
    units: list[ir.IRScopeUnit] = []
    trees: dict[ScopeId, ast.Module] = {}
    for name, source in sources.items():
        path = name.replace(".", "/") + ("/__init__.py" if name == "pkg" else ".py")
        tree = ast.parse(source)
        tac = tree if entry_mode is None else TACLoweringPass(path).lower_module(tree)
        scopes, graphs = builder.build_module(path, name, source, tac)
        index.register_module_units(scopes, graphs, intern, module_trees={scopes[0].scope_id: tree})
        trees[scopes[0].scope_id] = tree
        units.extend(scopes)
    index.finalize_reexports()
    roots = () if entry_mode is None else discover_entry_roots(entry_mode, index, intern)
    constraints = ConservativeConstraintBuilder().build_project_constraints(
        units,
        index,
        intern,
        norm,
        entry_roots=roots,
        module_trees=trees if authenticate_source else None,
        pointer_opts=pointer_opts,
    )
    solver = IncrementalPointsToSolver(
        intern, norm, index, StubTamperIndexView(), options=pointer_opts
    )
    solver.load_constraints(constraints)
    solver.solve_to_fixpoint()
    return _Project(intern, tuple(units), solver, constraints)


@pytest.mark.parametrize("override", [False, True])
def test_unittest_receiver_hint_infers_a_nominal_instance_without_closing_the_caller(
    override: bool,
) -> None:
    members = "    def test_probe(receiver): return receiver\n"
    if override:
        members += "    def __getattribute__(self, name): return getattr(other, name)\n"
    project = _run(
        {"test_fixture": "from unittest import TestCase\nclass TestFixture(TestCase):\n" + members},
        entry_mode=EntryPointDiscoveryMode.FRAMEWORK_AWARE_ROOTS,
    )
    scope = next(
        unit for unit in project.units if unit.qualname == "test_fixture.TestFixture.test_probe"
    )
    slot = project.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, scope.scope_id, "receiver")
    )
    value = project.solver.get_slot_val(slot)
    assert value.v_exact.is_empty()
    assert {project.intern.get_port(ids.PortId(port)).kind for port in value.omega_open} == {
        ids.OpenPortKind.UNRESOLVED_PARAM
    }
    assert not project.solver.is_all_callers_closed(scope.scope_id)
    support = [project.intern.get_atom(ids.AtomId(atom)) for atom in value.v_heur]
    if override:
        assert not support
    else:
        (candidate,) = support
        assert (candidate.kind, candidate.class_qualname) == (
            ids.AtomKind.INSTANCE,
            "test_fixture.TestFixture",
        )


@pytest.mark.parametrize("base", ("", "(object)"))
def test_library_roots_activate_private_calls_without_closing_external_parameters(
    base: str,
) -> None:
    sources = {
        "store": (
            f"class KVStore{base}:\n"
            "    def __init__(self, path): self.path = path\n"
            "    def set(self, key, /, value, *extra, persist, **kw): self._save(value)\n"
            "    def _save(self, value): pass\n"
            "    @staticmethod\n    def opaque(first): return first\n"
            "def zero(): return 3\n"
        ),
    }
    only_module = _run(sources, entry_mode=EntryPointDiscoveryMode.MODULE_TOP_ONLY)
    roots = _run(sources, entry_mode=EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN)
    edges = {(edge.caller_scope, edge.callee_qualname) for edge in roots.solver.call_edges()}
    edge = "store.KVStore.set", "store.KVStore._save"
    assert edge in edges and edge not in {
        (item.caller_scope, item.callee_qualname) for item in only_module.solver.call_edges()
    }
    assert all(item.callsite_line > 0 for item in roots.solver.call_edges())
    sites = [item for item in roots.constraints if item.synthetic_entry]
    assert len(sites) == 5 and all(item.stmt_id < -1 for item in sites)
    assert all(
        roots.solver.call_site_evidence(item.scope_id, item.stmt_id).opaque_effect for item in sites
    )
    units = {unit.qualname: unit.scope_id for unit in roots.units}
    assert not roots.solver.is_all_callers_closed(units["store.zero"])

    def parameter(scope: str, name: str) -> tuple[set[ids.OpenPortKind], set[ids.AtomId]]:
        slot = roots.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.PARAM, units[scope], name))
        value = roots.solver.get_slot_val(slot)
        return (
            {roots.intern.get_port(ids.PortId(port)).kind for port in value.omega_open},
            set(map(ids.AtomId, value.v_exact)),
        )

    for name in ("key", "value", "extra", "persist", "kw"):
        ports, known = parameter("store.KVStore.set", name)
        assert ids.OpenPortKind.UNRESOLVED_PARAM in ports and not known
    ports, known = parameter("store.KVStore.set", "self")
    assert ids.OpenPortKind.UNRESOLVED_PARAM in ports and len(known) == 1
    assert {roots.intern.get_atom(atom).class_qualname for atom in known} == {"store.KVStore"}
    ports, known = parameter("store.KVStore.opaque", "first")
    assert ids.OpenPortKind.UNRESOLVED_PARAM in ports and not known


def _call_targets(project: _Project, func_name: str) -> list[tuple[set[str], bool]]:
    results = []
    for scope in project.units:
        if scope.module_qualname != "entry":
            continue
        for stmt in scope.stmts:
            if not isinstance(stmt, ir.IRCallStmt) or stmt.func_var != func_name:
                continue
            slot = project.intern.intern_slot(ids.make_call_target_slot_desc(stmt.stmt_id))
            val = project.solver.get_slot_val(slot)
            names = {
                project.intern.get_atom(ids.AtomId(atom)).qualname for atom in val.all_known_atoms()
            }
            results.append((names, bool(val.omega_open)))
    return results


@pytest.mark.skipif(not hasattr(ast, "TypeAlias"), reason="PEP 695 requires Python 3.12")
def test_unemitted_type_parameter_keeps_shadowed_builtin_open() -> None:
    generic = _run({"entry": "def f[len](): return len(())\nf()"})
    ordinary = _run({"entry": "def f(): return len(())\nf()"})
    assert _call_targets(generic, "len") == [(set(), True)]
    [(names, _)] = _call_targets(ordinary, "len")
    assert names == {"builtins.len"}


def test_real_nested_relative_import_and_both_call_forms() -> None:
    project = _run(
        {
            "pkg": "",
            "pkg.sub": "def api():\n    return 1",
            "pkg.caller": "def main():\n    from .sub import api\n    api()\n    return api()",
        }
    )
    caller = next(unit for unit in project.units if unit.qualname == "pkg.caller.main")
    calls = [stmt for stmt in caller.stmts if isinstance(stmt, ir.IRCallStmt)]
    assert len(calls) == 2
    assert [
        any(
            edge.stmt_id == stmt.stmt_id
            and edge.kind is ConstraintKind.COPY
            and edge.dst_slot is not None
            and project.intern.get_slot(edge.dst_slot).kind is ids.SlotKind.CALL_TARGET_ANCHOR
            for edge in project.constraints
        )
        for stmt in calls
    ] == [True, True]
    assert {
        edge.callee_qualname
        for edge in project.solver.call_edges()
        if edge.caller_scope == "pkg.caller.main"
    } == {"pkg.sub.api"}


def test_package_field_and_solver_reach_child_api() -> None:
    project = _run(
        {"pkg": "", "pkg.sub": "def api():\n    pass", "entry": "import pkg.sub\npkg.sub.api()"}
    )
    pkg = project.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.MODULE, "pkg"))
    sub = project.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.MODULE, "pkg.sub"))
    field = project.intern.intern_slot(ids.make_field_slot_desc(pkg, "sub"))
    assert any(
        edge.dst_slot == field and edge.base_val is not None and edge.base_val.v_exact.contains(sub)
        for edge in project.constraints
    )
    assert {edge.callee_qualname for edge in project.solver.call_edges()} == {"pkg.sub.api"}


def test_typed_iteration_uses_both_protocol_sites_without_instance_shadow() -> None:
    source = """\
def shadow(): raise AssertionError('instance hook')
class Sequence:
    def __iter__(self): return self
    def __next__(self): return 3
def probe():
    items = Sequence()
    items.__next__ = shadow
    for item in items:
        return item
answer = probe()
"""
    actual: dict[str, object] = {}
    exec(source, actual)
    assert actual["answer"] == 3
    project = _run({"entry": source})
    edges = {
        edge.callee_qualname
        for edge in project.solver.call_edges()
        if edge.caller_scope == "entry.probe"
    }
    assert {"entry.Sequence.__iter__", "entry.Sequence.__next__"} <= edges
    assert "entry.shadow" not in edges


@pytest.mark.parametrize(
    ("asynchronous", "hooks"),
    [(False, ("__iter__", "__next__")), (True, ("__aiter__", "__anext__"))],
)
def test_typed_iteration_constraints_preserve_receiver_and_raw_advance(
    asynchronous: bool, hooks: tuple[str, str]
) -> None:
    scope_id = ScopeId(0)
    init_site, next_site, await_site = map(StmtId, (1, 2, 3))
    span = SITE[1]
    raw_target = "awaitable" if asynchronous else "item"
    init = ops.IRUnaryOp(
        init_site,
        span,
        "iterator",
        ops.UnaryOpKind.ITER_INIT,
        "source",
        is_async_iteration=asynchronous,
    )
    advance = ops.IRUnaryOp(
        next_site,
        span,
        raw_target,
        ops.UnaryOpKind.ITER_NEXT,
        "iterator",
        is_async_iteration=asynchronous,
    )
    await_item = ops.IRYieldFromStmt(await_site, span, "item", "awaitable", is_await=True)
    statements = (init, advance, await_item) if asynchronous else (init, advance)
    scope = ir.IRScopeUnit(
        scope_id,
        None,
        ir.ScopeKind.FUNCTION,
        "entry.collect",
        "entry",
        span.file_path,
        None,
        statements,
        frozenset({"source", "iterator", "awaitable", "item"}),
        frozenset(),
        (),
        (),
    )
    intern = ids.SessionInternTable()
    constraints = build_module_constraints(
        scope, StubSymbolIndexView(), intern, ConstantQuotientNormalizer(intern)
    )
    for statement, hook in zip((init, advance), hooks, strict=True):
        facts = [fact for fact in constraints if fact.stmt_id == statement.stmt_id]
        receiver = intern.intern_slot(ids.make_var_slot_desc(scope_id, statement.operand_var))
        target = intern.intern_slot(ids.make_var_slot_desc(scope_id, statement.target))
        callee = intern.intern_slot(ids.make_call_target_slot_desc(statement.stmt_id))
        result = intern.intern_slot(ids.make_anchor_slot_desc(statement.stmt_id))
        (load,) = (fact for fact in facts if fact.kind is ConstraintKind.LOAD_ATTR)
        (call,) = (fact for fact in facts if fact.kind is ConstraintKind.CALL)
        (copy,) = (fact for fact in facts if fact.kind is ConstraintKind.COPY)
        assert (load.src_slot, load.dst_slot, load.member_name) == (receiver, callee, hook)
        assert (call.src_slot, call.dst_slot, call.anchor_slot) == (callee, result, result)
        assert call.member_name == hook and not (call.pos_arg_slots or call.kw_arg_slots)
        assert (copy.src_slot, copy.dst_slot) == (result, target)
        assert all(
            any(
                fact.dst_slot == slot and fact.base_val is not None and fact.base_val.omega_open
                for fact in facts
            )
            for slot in (callee, target)
        )
    assert not any(fact.base_val is not None and fact.base_val.v_exact for fact in constraints)
    if asynchronous:
        (effect,) = (
            fact
            for fact in constraints
            if fact.stmt_id == await_site and fact.kind is ConstraintKind.CALL
        )
        raw_awaitable = intern.intern_slot(ids.make_var_slot_desc(scope_id, "awaitable"))
        item = intern.intern_slot(ids.make_var_slot_desc(scope_id, "item"))
        assert effect.pos_arg_slots == ((raw_awaitable, False),) and effect.dst_slot is None
        assert not any(
            fact.kind is ConstraintKind.COPY and fact.dst_slot == item for fact in constraints
        )
        assert any(
            fact.stmt_id == await_site
            and fact.dst_slot == item
            and fact.base_val is not None
            and fact.base_val.omega_open
            for fact in constraints
        )


def test_dotted_alias_equal_to_root_keeps_actual_child_candidate() -> None:
    project = _run(
        {
            "pkg": "def api():\n    return 'parent'",
            "pkg.sub": "def api():\n    return 'child'",
            "entry": "import pkg.sub as pkg\npkg.api()",
        }
    )
    assert {edge.callee_qualname for edge in project.solver.call_edges()} == {
        "pkg.api",
        "pkg.sub.api",
    }


def test_static_star_reaches_lexical_lookup_and_excludes_unexported_names() -> None:
    project = _run(
        {
            "provider": "__all__ = ['api']\ndef api():\n    pass\ndef hidden():\n    pass",
            "entry": "from provider import *\ndef wrapper():\n    api()\n    hidden()",
        }
    )
    assert _call_targets(project, "api") == [({"provider.api"}, False)]
    assert _call_targets(project, "hidden") == [(set(), False)]


@pytest.mark.parametrize(
    "imports",
    (
        "from provider import api\nfrom unknown import api",
        "from provider import *\nfrom unknown import *",
        "from provider import *\nfrom unknown import api",
    ),
)
def test_mixed_import_sources_keep_candidate_and_open_boundary(imports: str) -> None:
    project = _run({"provider": "def api():\n    pass", "entry": imports + "\napi()"})
    assert _call_targets(project, "api") == [({"provider.api"}, True)]


def test_exported_value_placeholder_is_not_an_exact_runtime_instance() -> None:
    project = _run(
        {
            "provider": "def f():\n    pass\napi = f",
            "entry": "from provider import api\napi()",
        }
    )
    assert _call_targets(project, "api") == [({"provider.f"}, True)]


def test_scalar_result_domains_do_not_confuse_identity_and_rich_comparison() -> None:
    project = _run(
        {
            "entry": "same = obj is other\nrich = obj == other\ntruth = not obj\n"
            "member = obj in other\nf = 1.5"
        }
    )
    scope = project.units[0]
    for name in ("same", "truth", "member", "rich", "f"):
        slot = project.intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, name))
        val = project.solver.get_slot_val(slot)
        atoms = [project.intern.get_atom(ids.AtomId(atom)) for atom in val.all_known_atoms()]
        if name == "rich":
            assert val.omega_open and not atoms
        elif name == "f":
            assert [(atom.kind, atom.qualname) for atom in atoms] == [
                (ids.AtomKind.CONST_FLOAT, "1.5")
            ]
        else:
            assert not val.omega_open and {atom.const_val for atom in atoms} == {True, False}
    operators = {
        stmt.target: stmt.stmt_id
        for stmt in scope.stmts
        if isinstance(stmt, ops.IRBinOp | ops.IRUnaryOp)
    }
    for name, site in operators.items():
        anchor = project.intern.intern_slot(ids.make_call_target_slot_desc(site))
        val = project.solver.get_slot_val(anchor)
        assert bool(val.omega_open) is (name != "same")


def test_package_init_relative_import_reuses_module_slot() -> None:
    project = _run(
        {
            "pkg": "from . import sub\nsub.api()",
            "pkg.sub": "def api():\n    return",
            "pkg.other": "def other():\n    return None",
        }
    )
    assert {edge.callee_qualname for edge in project.solver.call_edges()} == {"pkg.sub.api"}
    api = next(unit for unit in project.units if unit.qualname == "pkg.sub.api")
    ret = project.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.RET, api.scope_id, "return"))
    assert project.solver.get_slot_val(ret).v_exact.contains(
        project.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CONST_NONE, "None"))
    )


def test_builtin_and_relative_beyond_package_imports_remain_distinct() -> None:
    project = _run(
        {
            "entry": "import os\nfrom os import getenv\nfrom .. import missing\n"
            "first = getenv('HOME')\nsecond = os.getenv('PATH')\nmissing()"
        }
    )
    assert _call_targets(project, "getenv") == [({"os.getenv"}, False)]
    assert _call_targets(project, "missing") == [(set(), True)]
    assert {edge.callee_qualname for edge in project.solver.call_edges()} == {"os.getenv"}


@pytest.mark.parametrize("module", ("datetime", "unknown_external"))
def test_external_module_rebinding_shares_only_known_stdlib_candidates(module: str) -> None:
    project = _run(
        {
            "reader": f"import {module} as clock\ndef read(): return clock.datetime()",
            "entry": f"import {module}\nimport reader\ndef fixed(): return 17\n"
            f"{module}.datetime = fixed\nreader.read()",
        }
    )
    expected = {"entry.fixed"} if module == "datetime" else set()
    assert _call_targets(project, "") == []
    (caller,) = (unit for unit in project.units if unit.qualname == "reader.read")
    (call,) = (stmt for stmt in caller.stmts if isinstance(stmt, ir.IRCallStmt))
    slot = project.intern.intern_slot(ids.make_call_target_slot_desc(call.stmt_id))
    value = project.solver.get_slot_val(slot)
    assert not value.v_exact and value.omega_open
    assert {project.intern.get_atom(ids.AtomId(atom)).qualname for atom in value.v_heur} == expected
    assert not project.solver.call_site_evidence(caller.scope_id, call.stmt_id).callee_closed


def test_project_module_shadowing_a_stdlib_name_remains_exact() -> None:
    project = _run(
        {
            "datetime": "def fixed(): return 17",
            "entry": "import datetime as clock\nclock.fixed()",
        }
    )
    assert {e.callee_qualname for e in project.solver.call_edges()} == {"datetime.fixed"}
    assert all(e.provenance == "Exact" for e in project.solver.call_edges())


def test_local_parameter_shadows_static_star_binding() -> None:
    project = _run(
        {
            "provider": "def api():\n    pass",
            "entry": "from provider import *\ndef own():\n    pass\n"
            "def wrapper(api):\n    api()\nwrapper(own)",
        }
    )
    assert _call_targets(project, "api") == [({"entry.own"}, False)]


def test_existing_container_fields_and_weak_join_survive_expanded_ir_dispatch() -> None:
    project = _run({"entry": "key = 0.0\nitems = {0: 1}\nitems[key] = 2\nresult = items[key]"})
    scope = project.units[0]
    result = project.intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, "result"))
    value = project.solver.get_slot_val(result)
    assert {
        project.intern.get_atom(ids.AtomId(atom)).const_val for atom in value.all_known_atoms()
    } == {1, 2}


def test_existing_class_base_and_metaclass_constraints_still_solve() -> None:
    project = _run(
        {
            "entry": "class Meta:\n"
            "    def __new__(cls):\n        return cls\n"
            "    def __init__(self):\n        pass\n"
            "class Base:\n    pass\nclass Derived(Base, metaclass=Meta):\n    pass",
        }
    )
    cls = project.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, "entry.Derived"))
    base = project.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, "entry.Base"))
    bases = project.intern.intern_slot(ids.make_field_slot_desc(cls, "__bases__"))
    assert project.solver.get_slot_val(bases).v_exact.contains(base)
    assert {edge.callee_qualname for edge in project.solver.call_edges()} == {
        "entry.Meta.__new__",
        "entry.Meta.__init__",
    }


def test_nested_definition_uses_the_registered_runtime_qualname() -> None:
    project = _run(
        {
            "entry": "def factory():\n"
            "    def value(item):\n        return item\n"
            "    return value(7)\nresult = factory()\n"
        }
    )
    qualname = "entry.factory.<locals>.value"
    assert _call_targets(project, "value") == [({qualname}, False)]
    assert qualname in {edge.callee_qualname for edge in project.solver.call_edges()}
    slot = project.intern.intern_slot(ids.make_var_slot_desc(project.units[0].scope_id, "result"))
    result = project.solver.get_slot_val(slot)
    assert result.is_closed_exact()
    assert {project.intern.get_atom(ids.AtomId(atom)).const_val for atom in result.v_exact} == {7}


@pytest.mark.parametrize("asynchronous", [False, True])
def test_source_context_hooks_reach_solver_without_premature_async_binding(
    asynchronous: bool,
) -> None:
    modifier, prefix = ("async ", "a") if asynchronous else ("", "")
    project = _run(
        {
            "entry": "class Resource:\n"
            f"    {modifier}def __{prefix}enter__(self): return self\n"
            f"    {modifier}def __{prefix}exit__(self, typ, exc, tb): return False\n"
            f"{modifier}def entry():\n"
            f"    {modifier}with Resource() as held:\n        return held\n"
        },
        typed_context_protocol=True,
    )
    scope = next(unit for unit in project.units if unit.qualname == "entry.entry")
    (enter,) = (stmt for stmt in scope.stmts if isinstance(stmt, ops.IRWithEnter))
    assert enter.as_target is not None
    slot = project.intern.intern_slot(ids.make_var_slot_desc(scope.scope_id, enter.as_target))
    value = project.solver.get_slot_val(slot)
    classes = {project.intern.get_atom(ids.AtomId(atom)).class_qualname for atom in value.v_exact}
    assert value.omega_open and classes == (set() if asynchronous else {"entry.Resource"})
    targets = {edge.callee_qualname for edge in project.solver.call_edges()}
    assert {f"entry.Resource.__{prefix}enter__", f"entry.Resource.__{prefix}exit__"} <= targets
    exits = [stmt for stmt in scope.stmts if isinstance(stmt, ops.IRWithExit)]
    assert {stmt.exc_var is not None for stmt in exits} == {True, False}
    for site in (enter.stmt_id, *(step.stmt_id for step in exits)):
        anchor = project.intern.intern_slot(ids.make_call_target_slot_desc(site))
        result = project.solver.get_slot_val(anchor)
        assert result.v_exact and result.omega_open


def test_generator_yields_do_not_join_into_the_return_channel() -> None:
    project = _run(
        {
            "entry": "def direct():\n    yield 'resource'\n    return 17\n"
            "def delegated():\n    yield from direct()\n    return 19\n"
        }
    )
    for scope_name, returned in (("entry.direct", 17), ("entry.delegated", 19)):
        scope = next(unit for unit in project.units if unit.qualname == scope_name)
        ret = project.intern.intern_slot(
            ids.SlotDescriptor(ids.SlotKind.RET, scope.scope_id, "return")
        )
        slot = project.intern.intern_slot(
            ids.SlotDescriptor(ids.SlotKind.RET, scope.scope_id, "yield")
        )
        result = project.solver.get_slot_val(ret)
        assert result.is_closed_exact()
        assert {project.intern.get_atom(ids.AtomId(atom)).const_val for atom in result.v_exact} == {
            returned
        }
        yielded = project.solver.get_slot_val(slot)
        if scope_name == "entry.direct":
            assert yielded.is_closed_exact()
            assert {
                project.intern.get_atom(ids.AtomId(atom)).const_val for atom in yielded.v_exact
            } == {"resource"}
        else:
            assert yielded.omega_open


def test_decorated_generator_still_publishes_its_raw_definition_atom() -> None:
    project = _run(
        {
            "entry": "from contextlib import contextmanager\n"
            "@contextmanager\ndef manager():\n    yield 'resource'\n"
        }
    )
    scope = project.units[0]
    (definition,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRFuncDef))
    assert definition.is_generator and definition.decorator_vars
    (raw,) = (
        item.base_val
        for item in project.constraints
        if item.stmt_id == definition.stmt_id
        and item.kind is ConstraintKind.BASE_FACT
        and item.base_val is not None
        and item.base_val.is_closed_exact()
    )
    assert raw.is_closed_exact()
    (atom,) = raw.v_exact
    descriptor = project.intern.get_atom(ids.AtomId(atom))
    assert descriptor.kind is ids.AtomKind.FUNCTION and descriptor.qualname == "entry.manager"


def _explicit_base_names(project: _Project) -> tuple[set[str], bool]:
    cls = project.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.CLASS, "entry.Store"))
    slot = project.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.TUPLE_IDX, cls, encode_tuple_index_key(0))
    )
    evidence = project.solver.get_slot_val(slot)
    names = {
        project.intern.get_atom(ids.AtomId(atom)).qualname for atom in evidence.all_known_atoms()
    }
    return names, bool(evidence.omega_open)


def test_standard_object_is_published_as_a_class_base_through_tac() -> None:
    source = """
class Store(object):
    def read(self): return 7
def result():
    return Store().read()
value = result()
"""
    namespace: dict[str, object] = {}
    exec(source, namespace)
    assert namespace["value"] == 7
    project = _run({"entry": source}, entry_mode=EntryPointDiscoveryMode.MODULE_TOP_ONLY)
    assert _explicit_base_names(project) == ({"builtins.object"}, False)
    assert any(
        edge.caller_scope == "entry.result" and edge.callee_qualname == "entry.Store.read"
        for edge in project.solver.call_edges()
    )


@pytest.mark.parametrize(
    ("prefix", "suffix", "expected"),
    [
        ("class Shadow: pass\nobject = Shadow\n", "", {"entry.Shadow"}),
        ("class Shadow: pass\n", "object = Shadow\n", {"entry.Shadow"}),
        ("def mutate():\n    global object\n    object = 1\n", "", {"1"}),
        ("import builtins as namespace\n", "", set()),
        ("from external import *\n", "", set()),
        ("import sys\nreplacement = sys.modules\n", "", set()),
        ("lookup = globals\n", "", set()),
    ],
)
def test_object_rebinding_and_namespace_access_keep_the_base_open(
    prefix: str, suffix: str, expected: set[str]
) -> None:
    project = _run(
        {"entry": prefix + "class Store(object): pass\n" + suffix},
        entry_mode=EntryPointDiscoveryMode.MODULE_TOP_ONLY,
    )
    assert _explicit_base_names(project) == (expected, True)


@pytest.mark.parametrize(
    ("prefix", "base", "constructor", "suffix"),
    (
        ("class Shadow: pass\nobject = Shadow\n", "object", "", ""),
        ("class Shadow: pass\n", "object", "", "object = Shadow\n"),
        ("def mutate():\n    global object\n    object = 1\n", "object", "", ""),
        ("import builtins as ns\n", "object", "", ""),
        ("from external import *\n", "object", "", ""),
        ("def factory(): return object\n", "factory()", "", ""),
        ("", "object", "    def __new__(cls): return 1\n", ""),
    ),
)
def test_unproved_object_entry_never_publishes_a_known_external_receiver(
    prefix: str, base: str, constructor: str, suffix: str
) -> None:
    source = (
        prefix
        + f"class Store({base}):\n"
        + constructor
        + "    def read(self): return self._helper()\n"
        "    def _helper(self): return 7\n" + suffix
    )
    project = _run({"entry": source}, entry_mode=EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN)
    (scope,) = (unit for unit in project.units if unit.qualname == "entry.Store.read")
    self_slot = project.intern.intern_slot(
        ids.SlotDescriptor(ids.SlotKind.PARAM, scope.scope_id, "self")
    )
    value = project.solver.get_slot_val(self_slot)
    assert not value.all_known_atoms()
    assert any(
        project.intern.get_port(ids.PortId(port)).kind is ids.OpenPortKind.UNRESOLVED_PARAM
        for port in value.omega_open
    )
    assert not any(
        edge.caller_scope == "entry.Store.read" and edge.callee_qualname == "entry.Store._helper"
        for edge in project.solver.call_edges()
    )


def test_named_tuple_slots_and_read_index_come_from_actual_ir_producers() -> None:
    elements = ", ".join(str(i) for i in range(17))
    source = (
        "def pick(items, key):\n"
        f"    fixed = ({elements})\n"
        '    expanded = ("head", *items, "tail")\n'
        "    actual = fixed[key]\n"
        "    return expanded[key]\n"
    )
    project = _run({"entry": source}, entry_mode=EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN)
    scope = next(unit for unit in project.units if unit.qualname == "entry.pick")
    allocations = {stmt.target: stmt for stmt in scope.stmts if isinstance(stmt, ir.IRAllocObj)}
    constraints = project.constraints
    for name, arity in (("fixed", 17), ("expanded", None)):
        allocation = allocations[name]
        related = [item for item in constraints if item.stmt_id == allocation.stmt_id]
        (allocation_fact,) = (
            item
            for item in related
            if item.kind is ConstraintKind.BASE_FACT and item.base_val and item.base_val.v_exact
        )
        elements = allocation_fact.tuple_elements
        if arity is None:
            assert elements is None
        else:
            assert elements is not None and len(elements) == arity
            assert tuple(project.intern.get_slot(slot).key_label for slot in elements) == (
                allocation.elem_vars
            )
        indexed = [
            project.intern.get_slot(item.dst_slot).key_label
            for item in related
            if item.dst_slot is not None
            and project.intern.get_slot(item.dst_slot).kind is ids.SlotKind.TUPLE_IDX
        ]
        assert not indexed
    reads = [item for item in constraints if item.kind is ConstraintKind.LOAD_SUBSCR]
    assert len(reads) == 2
    for item in reads:
        assert item.index_slot is not None
        assert project.intern.get_slot(item.index_slot) == ids.SlotDescriptor(
            ids.SlotKind.PARAM, scope.scope_id, "key"
        )


@pytest.mark.parametrize(
    ("mode", "budget", "indexed_width"),
    (
        (ContainerSensitivityMode.COARSE_ELEM, 32, 0),
        (ContainerSensitivityMode.TUPLE_EXACT_DICT_CONST, 2, 0),
        (ContainerSensitivityMode.TUPLE_EXACT_DICT_CONST, 3, 3),
        (ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY, 17, 17),
    ),
)
def test_eager_tuple_slots_follow_pointer_options_and_keep_fixed_layout(
    mode: ContainerSensitivityMode, budget: int, indexed_width: int,
) -> None:
    width = max(3, indexed_width)
    options = PointerAnalysisOptions(container_sensitivity=mode, max_tuple_exact_slots=budget)
    source = (
        "def describe(unknown):\n"
        f"    fixed = ({', '.join(map(str, range(width)))})\n"
        "    empty = ()\n"
        "    spread = (*unknown, 31)\n"
        "    return fixed, empty, spread\n"
    )
    project = _run(
        {"entry": source}, entry_mode=EntryPointDiscoveryMode.MODULE_TOP_ONLY, pointer_opts=options,
    )
    scope = next(unit for unit in project.units if unit.qualname == "entry.describe")
    allocations = {stmt.target: stmt for stmt in scope.stmts if isinstance(stmt, ir.IRAllocObj)}
    for name, arity in (("fixed", width), ("empty", 0), ("spread", None)):
        allocation = allocations[name]
        related = [item for item in project.constraints if item.stmt_id == allocation.stmt_id]
        (fact,) = (
            item for item in related if item.base_val is not None and item.base_val.v_exact
        )
        descriptors = [
            project.intern.get_slot(item.dst_slot)
            for item in related if item.kind is ConstraintKind.COPY and item.dst_slot is not None
        ]
        indexes = [slot.key_label for slot in descriptors if slot.kind is ids.SlotKind.TUPLE_IDX]
        wildcard_copies = sum(slot.kind is ids.SlotKind.FIELD_ANY for slot in descriptors)
        assert wildcard_copies == len(allocation.elem_vars)
        if arity is None:
            assert fact.tuple_elements is None
            assert any(item.base_val and item.base_val.omega_open for item in related)
            assert not indexes
        else:
            assert fact.tuple_elements is not None and len(fact.tuple_elements) == arity
            assert indexes == [
                encode_tuple_index_key(i) for i in range(indexed_width if arity else 0)
            ]


def test_dictionary_layout_requires_a_private_read_only_literal() -> None:
    project = _run(
        {
            "entry": (
                "def read(key):\n"
                '    mapping = {"a": "first", "b": "second"}\n'
                "    alias = mapping\n"
                "    return alias[key]\n"
                "def write(key):\n"
                '    mapping = {"a": "first", "b": "second"}\n'
                "    alias = mapping\n"
                '    alias["a"] = "new"\n'
                "    return alias[key]\n"
                "def escape(key):\n"
                '    mapping = {"a": "first", "b": "second"}\n'
                "    unknown(mapping)\n"
                "    return mapping[key]\n"
            )
        },
        entry_mode=EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN,
    )
    (fact,) = (item for item in project.constraints if item.dictionary_layout is not None)
    layout = fact.dictionary_layout
    assert layout is not None and len(layout.entries) == 2
    scope = next(unit for unit in project.units if unit.qualname == "entry.read")
    assert fact.scope_id == scope.scope_id
    (allocation,) = (stmt for stmt in scope.stmts if isinstance(stmt, ir.IRAllocObj))
    assert tuple(
        (project.intern.get_slot(key).key_label, project.intern.get_slot(value).key_label)
        for key, value in layout.entries
    ) == tuple(zip(allocation.key_vars, allocation.elem_vars, strict=True))
    assert tuple(project.intern.get_slot(slot).key_label for slot in layout.read_keys) == ("key",)


def _dict_key_births(source: str, *, authenticate_source: bool = True) -> set[str]:
    project = _run(
        {"entry": source},
        entry_mode=EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN,
        authenticate_source=authenticate_source,
    )
    names = set()
    for item in project.constraints:
        if item.native_key_identity and item.base_val is not None:
            (atom,) = item.base_val.v_exact
            names.add(project.intern.get_atom(ids.AtomId(atom)).qualname)
    return names


def test_native_dictionary_identities_have_unique_unconditional_source_births() -> None:
    source = (
        "class A: pass\n"
        "def handle(): return 'result'\n"
        "class Repeated: pass\n"
        "old = Repeated\n"
        "class Repeated: pass\n"
        "result = handle()\n"
    )
    assert _dict_key_births(source) == {"entry.A", "entry.handle"}
    assert not _dict_key_births(source, authenticate_source=False)


def test_certified_dictionary_initial_contents_are_deferred_to_typed_transfer() -> None:
    project = _run(
        {"entry": "class Key: pass\ndef read():\n    d = {Key: 'value'}\n    return d[Key]\n"},
        entry_mode=EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN,
        authenticate_source=True,
    )
    (fact,) = (item for item in project.constraints if item.dictionary_layout is not None)
    assert fact.dictionary_layout is not None and fact.dictionary_layout.defer_initial_fields
    (initializer,) = (
        item
        for item in project.constraints
        if item.stmt_id == fact.stmt_id
        and item.dst_slot is not None
        and project.intern.get_slot(item.dst_slot).kind is ids.SlotKind.FIELD_ANY
    )
    assert initializer.deferred_dictionary_initializer


@pytest.mark.parametrize(
    "other_source",
    (
        "class Custom(metaclass=type): pass\n",
        "if condition:\n    class Conditional: pass\n",
        "def alter(mapping):\n    return mapping['arbitrary']\n",
        "def write():\n    global A\n    A = 0\n",
        "import builtins\n",
        "invoke_external()\n",
        "def before(x: globals().__setitem__('A', object)): pass\n",
        "def before() -> globals().__setitem__('A', object): pass\n",
        "class Owner:\n    x: locals().__setitem__('y', A) = 1\n",
    ),
)
def test_native_dictionary_identity_proof_excludes_dynamic_namespaces(other_source: str) -> None:
    assert not _dict_key_births("class A: pass\n" + other_source)


def test_eager_annotation_cannot_certify_a_stale_dictionary_key() -> None:
    source = (
        "class First: pass\nclass Second: pass\n"
        "def before(x: globals().__setitem__('First', Second)): pass\n"
        "def choose():\n    values = {First: 'first', Second: 'second'}\n    return values[First]\n"
        "result = choose()\n"
    )
    native: dict[str, object] = {}
    exec(compile(source, "entry.py", "exec", dont_inherit=True), native)
    assert native["result"] == "second"
    project = _run(
        {"entry": source},
        entry_mode=EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN,
        authenticate_source=True,
    )
    module = next(scope for scope in project.units if scope.kind is ir.ScopeKind.MODULE)
    slot = project.intern.intern_slot(ids.make_var_slot_desc(module.scope_id, "result"))
    value = project.solver.get_slot_val(slot)
    known = {project.intern.get_atom(ids.AtomId(atom)).const_val for atom in value.v_exact}
    assert native["result"] in known
    assert value.omega_open
    assert not any(item.native_key_identity for item in project.constraints)


@pytest.mark.parametrize(
    ("prefix", "authenticate", "inert"),
    (
        ("", True, True),
        ("", False, False),
        ("def before(value: globals().__setitem__('next', tuple)): pass\n", True, False),
    ),
)
def test_iterator_constraints_carry_the_original_declaration_status(
    prefix: str, authenticate: bool, inert: bool
) -> None:
    project = _run(
        {"entry": prefix + "row = next(zip((1,), ('right',)))\n"},
        entry_mode=EntryPointDiscoveryMode.PUBLIC_API_AND_MAIN,
        authenticate_source=authenticate,
    )
    calls = [
        item
        for item in project.constraints
        if item.kind is ConstraintKind.CALL and not item.synthetic_entry
    ]
    assert len(calls) == 2
    assert all(item.iterator_declarations_inert is inert for item in calls)


@pytest.mark.parametrize(
    ("prefix", "after_marker", "extra", "use_source", "exact"),
    [
        (
            "import os\nfrom threading import Thread\ndef before(flag=True): pass\n",
            "",
            {},
            True,
            True,
        ),
        ("", "", {}, False, False),
        ("TypeError = str\n", "", {}, True, False),
        (
            "def before(x: globals().__setitem__('TypeError', str)): pass\n",
            "",
            {},
            True,
            False,
        ),
        (
            "",
            "    def later(self, x: locals().__setitem__('__new__', str)): pass\n",
            {},
            True,
            False,
        ),
        ("from sys import _getframe\n", "", {}, True, False),
        ("import json\n", "", {"json": "value = 1"}, True, False),
        ("", "    unrelated()\n", {}, True, False),
        ("def mutate():\n    global TypeError\n    TypeError = str\n", "", {}, True, False),
    ],
)
def test_literal_exception_initializer_requires_the_original_lexical_snapshot(
    prefix: str,
    after_marker: str,
    extra: dict[str, str],
    use_source: bool,
    exact: bool,
) -> None:
    project = _run(
        {
            "entry": prefix + "class Store(object):\n"
            "    marker = TypeError('string argument')\n" + after_marker,
            **extra,
        },
        entry_mode=EntryPointDiscoveryMode.MODULE_TOP_ONLY,
        authenticate_source=use_source,
    )
    body = next(scope for scope in project.units if scope.qualname == "entry.Store")
    (call,) = (
        stmt
        for stmt in body.stmts
        if isinstance(stmt, ir.IRCallStmt) and stmt.func_var == "TypeError"
    )
    markers = {item.stmt_id for item in project.constraints if item.literal_typeerror_initializer}
    assert markers == ({call.stmt_id} if exact else set())
    anchor = project.intern.intern_slot(ids.make_call_target_slot_desc(call.stmt_id))
    evidence = project.solver.get_slot_val(anchor)
    targets = {project.intern.get_atom(ids.AtomId(atom)).qualname for atom in evidence.v_exact}
    assert ("builtins.TypeError" in targets) is exact
    if exact:
        assert targets == {"builtins.TypeError"} and evidence.is_closed_exact()


@pytest.mark.parametrize(
    ("suffix", "additional", "snapshot", "expected"),
    [
        ("", {}, True, True),
        ("", {}, False, None),
        (
            "    def query(self: (value := 23)): return self.value\n",
            {},
            True,
            False,
        ),
        (
            "",
            {"other": "def before(arg: globals().__setitem__('value', 23)): pass\n"},
            True,
            False,
        ),
        ("    marker = opaque()\n", {}, True, False),
        ("\ndel Store.value\n", {}, True, False),
        (
            "\ngetter = getattr\nsetter = getter(type, '__' + 'setattr__')\n"
            "setter(Store, 'value', 23)\n",
            {},
            True,
            False,
        ),
        (
            "\nfrom operator import attrgetter as acquire\n"
            "acquire('__setattr__')(type)(Store, 'value', 23)\n",
            {},
            True,
            False,
        ),
    ],
)
def test_namespace_fact_records_what_original_class_source_proves(
    suffix: str, additional: dict[str, str], snapshot: bool, expected: bool | None
) -> None:
    project = _run(
        {
            "entry": "class Store(object):\n    value = 17\n" + suffix,
            **additional,
        },
        authenticate_source=snapshot,
        entry_mode=EntryPointDiscoveryMode.MODULE_TOP_ONLY,
    )
    module = next(unit for unit in project.units if unit.qualname == "entry")
    definition = next(stmt for stmt in module.stmts if isinstance(stmt, ir.IRClassDef))
    (item,) = (
        item
        for item in project.constraints
        if item.stmt_id == definition.stmt_id and item.kind is ConstraintKind.BASE_FACT
    )
    assert item.source_passive_class_namespace is expected


@pytest.mark.parametrize(
    ("suffix", "snapshot", "published"),
    [
        ("def inspect(obj, name): return getattr(obj, name)", True, True),
        ("getter = getattr", True, False),
        ("def change(obj, name, new): return setattr(obj, name, new)", True, False),
        ("def probe(arg: (value := 23)): pass", True, False),
        ("", False, False),
    ],
)
def test_class_call_declaration_does_not_certify_a_passive_namespace(
    suffix: str, snapshot: bool, published: bool
) -> None:
    source = "class Store(object):\n    value = factory(17, active=True)\n" + suffix
    project = _run(
        {"entry": source},
        authenticate_source=snapshot,
        entry_mode=EntryPointDiscoveryMode.MODULE_TOP_ONLY,
    )
    owner = next(unit for unit in project.units if unit.qualname == "entry.Store")
    (source_call,) = (stmt for stmt in owner.stmts if isinstance(stmt, ir.IRCallStmt))
    module = next(unit for unit in project.units if unit.qualname == "entry")
    definition = next(stmt for stmt in module.stmts if isinstance(stmt, ir.IRClassDef))
    (fact,) = (
        item
        for item in project.constraints
        if item.stmt_id == definition.stmt_id
        and item.kind is ConstraintKind.BASE_FACT
        and item.dst_slot is not None
        and project.intern.get_slot(item.dst_slot).kind is ids.SlotKind.VAR
    )
    assert fact.source_class_calls == ((source_call.stmt_id,) if published else None)
    assert fact.source_passive_class_namespace is not True
