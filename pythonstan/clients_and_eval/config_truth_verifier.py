"""Verify configuration effects with paired runs of the production pipeline."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from enum import Enum
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TypeAlias

from pythonstan.clients_and_eval.config_call_probes_v31 import native_probes
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops, options
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator, SessionOutput

_Setting: TypeAlias = options.PointerAnalysisOptions | options.AbstractInterpOptions
_Choice: TypeAlias = Enum | int | bool | tuple[options.MethodContextRule, ...] | options.FixpointPlan
_Measured: TypeAlias = tuple[object, ...] | None
_Observe: TypeAlias = Callable[[SessionOutput], _Measured]
_FactLabel: TypeAlias = int | str | bytes | tuple[str, str]

_POINTER = options.PointerAnalysisOptions()
_LOCAL = options.AbstractInterpOptions()
_POLICY = options.ContextPolicyKind
_CALL_CONTEXT = replace(_POINTER, context_policy=_POLICY.CALL_1)
_NO_CONTEXT = replace(_POINTER, context_policy=_POLICY.INSENSITIVE)


@dataclass(frozen=True, slots=True)
class OptionDifferentialProbe:
    """Specify two settings and the expected direction of one production effect."""

    option: str
    source: str
    choices: tuple[_Choice, _Choice]
    observe: _Observe
    expected: tuple[_Measured, _Measured]
    settings: _Setting = _POINTER
    global_base: bool = True
    backfill: bool = False
    max_slice_stmts: int = 4000


@dataclass(frozen=True, slots=True)
class OptionDifferentialEvidence:
    """Record the measured pair, or why this option remains unverified."""

    option: str
    lower: _Measured = None
    upper: _Measured = None
    verified: bool = False
    reason: str = ""


@dataclass(frozen=True, slots=True)
class ConfigTruthReport:
    """Results over every authoritative pointer and local interpretation field."""

    total: int
    verified_live: int
    dead_options: tuple[str, ...]
    evidence: tuple[OptionDifferentialEvidence, ...]


def _facts(opened: bool, *names: _FactLabel) -> _Measured:
    return tuple((type(item).__name__, item) for item in sorted(names, key=repr)), opened


def _measure(out: SessionOutput, value: ProductLatticeVal) -> _Measured:
    if value.v_heur:
        return None
    descriptors = map(out.intern.get_atom, map(ids.AtomId, value.v_exact))
    names = (
        (desc.kind.name, desc.qualname) if desc.const_val is None else desc.const_val
        for desc in descriptors
    )
    return _facts(bool(value.omega_open), *names)


def _scope(out: SessionOutput, qualname: str) -> ir.IRScopeUnit:
    index = out.sym_index
    units = map(index.get_scope_unit, index.scope_ids_in_project())
    return next(unit for unit in units if unit.qualname == qualname)


def _slot(desc: ids.SlotDescriptor, out: SessionOutput) -> ProductLatticeVal | None:
    for slot in map(ids.SlotId, range(out.intern.slot_count())):
        if out.intern.get_slot(slot) == desc:
            return out.pt_solver.get_slot_val(slot)
    return None


def _module_value(name: str, out: SessionOutput) -> _Measured:
    value = _slot(ids.make_var_slot_desc(_scope(out, "sample").scope_id, name), out)
    return _measure(out, value) if value is not None else None


def _query(
    qualname: str, statement: type[ir.IRStmt], out: SessionOutput, *, callee: str | None = None
) -> _Measured:
    (stmt,) = (
        item
        for item in _scope(out, qualname).stmts
        if isinstance(item, statement)
        and (callee is None or (isinstance(item, ir.IRCallStmt) and item.func_var == callee))
    )
    value = out.refined_queries.get(stmt.stmt_id)
    return _measure(out, value) if value is not None else None


def _entry_port(out: SessionOutput) -> _Measured:
    desc = ids.SlotDescriptor(ids.SlotKind.PARAM, _scope(out, "sample.api").scope_id, "value")
    value = _slot(desc, out)
    if value is None:
        return None
    ports = map(out.intern.get_port, map(ids.PortId, value.omega_open))
    return tuple(sorted(port.kind.value for port in ports))


def _worklist(out: SessionOutput) -> _Measured:
    (event,) = (event for event in out.telemetry_events if event.event_name == "solve")
    return dict(event.counters)["steps"], _module_value("result", out)


def _local_work(
    event: str, names: tuple[str, ...], observe: _Observe, out: SessionOutput
) -> _Measured:
    rows = [
        dict(item.counters)
        for item in out.telemetry_events
        if (item.stage, item.event_name) == ("Stage2_Local", event)
    ]
    if not rows or any(name not in row for row in rows for name in names):
        return None
    return (*(sum(row[name] for row in rows) for name in names), observe(out))


def _fixpoint(counter: str, out: SessionOutput) -> _Measured:
    return _local_work("root_fixpoint", (counter,), _TUPLE_RESULT, out)


def _truth_ops(out: SessionOutput) -> _Measured:
    body = _scope(out, "sample").stmts
    return (
        sum(isinstance(stmt, ops.IRUnaryOp) for stmt in body),
        tuple(stmt.func_var for stmt in body if isinstance(stmt, ir.IRCallStmt)),
    )


_ECHO = 'def echo(value): return value\nfirst = echo(41)\nsecond = echo("second")\n'
_TUPLE = 'def choose(): return ("first", "second")[1 + 0]\n'
_TUPLE_RESULT = partial(_query, "sample.choose", ir.IRLoadSubscr)
_RULE = options.MethodContextRule("sample", "sample.echo", _POLICY.CALL_1)
_SCALAR = options.ScalarDomainLevel
_INT_TOP = (ids.AtomKind.INT_TOP.name, "builtins.int")
_CONTAINERS = options.ContainerDomainLevel
_SENSITIVITY = options.ContainerSensitivityMode
_INTERPROC_MODE = options.InterprocSliceMode
_ENTRY = options.EntryPointDiscoveryMode
_SCHEDULE = options.WorklistSchedulePolicy
_STDLIB_TIER = options.StdlibSummaryTier
_TRACE = options.TracePartitionMode
_FIXED = _TRACE.HEURISTIC_FIXED
_EXCEPTIONS = options.ExceptionPrecisionMode
_NO_BRANCH = replace(_LOCAL, enable_branch_refinement=False)


_combined_probe = partial(OptionDifferentialProbe, settings=_LOCAL)
_local_probe = partial(_combined_probe, global_base=False)
_context_probe = partial(
    OptionDifferentialProbe,
    observe=partial(_module_value, "first"),
    expected=(_facts(True, 41, "second"), _facts(False, 41)),
)
_local_subscript_probe = partial(_local_probe, observe=_TUPLE_RESULT)
_worklist_probe = partial(OptionDifferentialProbe, observe=_worklist)
_unmeasured = partial(OptionDifferentialEvidence, reason="No proven public differential.")
_partition_probe = partial(
    _local_subscript_probe,
    source="def choose():\n    x = 1\n    if x <= 0:\n        box = (11,)\n"
    "    else:\n        box = {0: 22}\n    return box[0]\nresult = choose()\n",
    expected=(_facts(True), _facts(False, 11, 22)),
    settings=replace(_NO_BRANCH, max_partitions_per_block=4, trace_partition_mode=_FIXED),
)
_global_result_probe = partial(OptionDifferentialProbe, observe=partial(_module_value, "result"))
_global_tuple_probe = partial(
    _global_result_probe,
    source='pair=("first","second")\nalias=pair\noffset=1\nindex=offset\nresult=alias[index]\n',
    expected=(_facts(False, "first", "second"), _facts(False, "second")),
)
_inline_work = partial(
    _local_work,
    "interproc_calls",
    ("inline_evaluations", "summary_evaluations", "summary_reuses"),
    partial(_query, "sample._entry", ir.IRCallStmt),
)


def _fixpoint_probes() -> tuple[OptionDifferentialProbe, ...]:
    source = (
        "def choose():\n    i = 0\n    if i < 0:\n        return -1\n"
        "    while i < 3:\n        i = i + 1\n        if i < 0:\n            break\n"
        '    if i > 10:\n        box = ("bad",)\n    else:\n        box = ("good",)\n'
        "    return box[0]\nresult = choose()\n"
    )
    exact = _facts(False, "good")
    settings = replace(_LOCAL, widening_delay=1, trace_partition_mode=_TRACE.UNPARTITIONED)
    widened = partial(_fixpoint, "widening_steps")
    narrowed = partial(_fixpoint, "narrowing_passes_run")
    one_pass = replace(settings, narrowing_iterations=1)
    cases = (
        ("widening_delay", (1, 8), widened, (3, 0), replace(settings, enable_narrowing=False)),
        ("enable_narrowing", (False, True), narrowed, (0, 1), one_pass),
        ("narrowing_iterations", (0, 4), narrowed, (0, 4), settings),
    )
    return tuple(
        _local_probe(option, source, choices, observe, ((lo, exact), (hi, exact)), settings=config)
        for option, choices, observe, (lo, hi), config in cases
    )


_PROBES = (*native_probes(OptionDifferentialProbe),
    OptionDifferentialProbe(
        "fixpoint",
        "def hub(x): return x\ndef relay(x): return hub(x)\nresult=relay(17)\nother=relay(missing)\n",
        (options.FixpointPlan(split_provenance=False), options.FixpointPlan()),
        partial(_module_value, "result"),
        (_facts(True, 17), _facts(False, 17)),
    ),
    _context_probe("context_policy", _ECHO, (_POLICY.INSENSITIVE, _POLICY.CALL_1)),
    _context_probe("method_context_rules", _ECHO, ((), (_RULE,)), settings=_NO_CONTEXT),
    _context_probe(
        "keyword_context_mode",
        "def echo(value, **kw): return value\nfirst=echo(41,a=True)\n"
        'second=echo("second",b=True)\n',
        (options.KeywordContextMode.NONE, options.KeywordContextMode.RECEIVER_KEY_V1),
        settings=_NO_CONTEXT,
    ),
    _global_tuple_probe("container_sensitivity", choices=(_SENSITIVITY.COARSE_ELEM, _SENSITIVITY.TUPLE_EXACT_DICT_CONST)),
    _global_tuple_probe("max_tuple_exact_slots", choices=(1, 2)),
    _global_result_probe(
        "max_dict_exact_keys",
        'def choose():\n    mapping = {"a": "first", "b": "second"}\n    alias = mapping\n'
        '    literal = "a"\n    key = literal\n    return alias[key]\nresult = choose()\n',
        (1, 2),
        expected=(_facts(False, "first", "second"), _facts(False, "first")),
    ),
    _global_result_probe(
        "enable_dict_identity_keys",
        'class First: pass\ndef second(): return "other handler"\nsame = First\ndef choose():\n'
        '    mapping = {First: "overwritten", second: "other", same: "selected"}\n'
        "    alias = First\n    return mapping[alias]\nresult = choose()\n",
        (False, True),
        expected=(_facts(False, "other", "overwritten", "selected"), _facts(False, "selected")),
    ),
    _global_result_probe(
        "heap_context_depth",
        "class Box: pass\ndef make(): return Box()\na=make()\nb=make()\n"
        'a.v="left"\nb.v="right"\nresult=a.v\n',
        (0, 1),
        expected=(_facts(True, "left", "right"), _facts(True, "left")),
        settings=_CALL_CONTEXT,
    ),
    _global_result_probe(
        "mro_and_descriptor_mode",
        "class Box: pass\nresult=Box()\n",
        (options.MRODescriptorMode.DISABLED, options.MRODescriptorMode.FULL_C3_AND_DESCRIPTORS),
        expected=(_facts(True), _facts(True, (ids.AtomKind.INSTANCE.name, "sample.Box"))),
    ),
    _global_result_probe(
        "stdlib_summary_tier",
        "from contextlib import contextmanager\n@contextmanager\ndef cm(): yield 47\n"
        "with cm() as entered:\n    result=entered\n",
        (_STDLIB_TIER.MINIMAL_BUILTINS, _STDLIB_TIER.TIER2_WITH_STUBS),
        expected=(_facts(True), _facts(True, 47)),
    ),
    OptionDifferentialProbe(
        "entry_point_discovery",
        "def api(value): return value\n",
        (_ENTRY.MODULE_TOP_ONLY, _ENTRY.FRAMEWORK_AWARE_ROOTS),
        _entry_port,
        ((), ("UnresolvedParam",)),
    ),
    _global_result_probe(
        "max_const_quotient_k",
        "if a:\n    result=1\nelif b:\n    result=2\nelse:\n    result=3\n",
        (2, 4),
        expected=(_facts(False, _INT_TOP), _facts(False, 1, 2, 3)),
    ),
    _worklist_probe(
        "max_solver_steps",
        "\n".join(f"a{i}=1" for i in range(1050)) + "\nresult=a1049\n",
        (1000, 5000),
        expected=((1000, _facts(True, 1)), (1051, _facts(False, 1))),
        settings=replace(_POINTER, worklist_schedule_policy=_SCHEDULE.FIFO),
    ),
    _worklist_probe(
        "worklist_schedule_policy",
        "a=1\nb=a\na=2\nresult=b\n",
        (_SCHEDULE.FIFO, _SCHEDULE.LIFO_SCC_PRIORITY),
        expected=((3, _facts(False, 1, 2)), (5, _facts(False, 1, 2))),
    ),
    _local_subscript_probe(
        "scalar_domain_level",
        _TUPLE,
        (_SCALAR.ATOMS_ONLY, _SCALAR.CONSTS_PLUS_INTERVAL_AND_STR_PATTERN),
        expected=(_facts(True), _facts(False, "second")),
    ),
    _local_subscript_probe(
        "max_const_ints",
        "def choose(flag):\n    if flag:\n        x=1\n    else:\n        x=2\n"
        "    return (x + 3,)[0]\n",
        (1, 4),
        expected=(_facts(True, _INT_TOP), _facts(True, 4, 5)),
    ),
    _local_subscript_probe(
        "max_const_strs",
        "def choose(flag):\n    if flag:\n        x='left'\n    else:\n        x='right'\n"
        "    return (x + '!',)[0]\n",
        (1, 4),
        expected=(
            _facts(True, (ids.AtomKind.STR_TOP.name, "builtins.str")),
            _facts(True, "left!", "right!"),
        ),
    ),
    _local_subscript_probe(
        "container_domain_level",
        _TUPLE,
        (_CONTAINERS.HEAP_SLOTS_ONLY, _CONTAINERS.FULL_VIEWS_AND_ITERATORS),
        expected=(_facts(False, "first", "second"), _facts(False, "second")),
    ),
    _local_subscript_probe(
        "max_tuple_len_exact",
        'def choose(): return ("first", "second", "third")[1 + 0]\n',
        (1, 3),
        expected=(_facts(False, "second", "third"), _facts(False, "second")),
    ),
    _local_subscript_probe(
        "max_tuple_alts",
        "def choose(flag):\n    one=('a',)\n    two=('b','extra')\n"
        "    x=one if flag else two\n    return x[-1]\n",
        (1, 4),
        expected=(_facts(False, "a", "b", "extra"), _facts(False, "a", "extra")),
    ),
    _local_subscript_probe(
        "max_dict_parts",
        'def choose(): return {"yes": "good", "no": "bad"}["yes"]\n',
        (1, 2),
        expected=(_facts(False, "good", "bad"), _facts(False, "good")),
    ),
    _local_subscript_probe(
        "enable_branch_refinement",
        "def choose():\n    value=3\n    if value < 2:\n        index=0\n"
        '    else:\n        index=1\n    return ("bad", "good")[index]\n',
        (False, True),
        expected=(_facts(True), _facts(False, "good")),
    ),
    _local_probe("enable_short_circuit_cofactoring", 'result="" or right()\n', (False, True), _truth_ops, ((2, ("right",)), (0, ("right",)))),
    _local_subscript_probe("enable_strong_updates", 'def choose():\n    d={0:"first"}\n    d[0]="second"\n    return d[0]\nresult=choose()\n', (False, True), expected=(_facts(True, "first", "second"), _facts(False, "second"))),
    _combined_probe(
        "range_enum_window",
        "def _entry():\n    for value in range(3):\n        empty = iter(range(0))\n"
        "        return next(empty, value)\n    return 71\nresult = _entry()\n",
        (1, 3),
        partial(_query, "sample._entry", ir.IRCallStmt, callee="next"),
        (_facts(True), _facts(False, 0)),
    ),
    OptionDifferentialProbe(
        "reflective_name_window",
        'def _entry():\n    class Record:\n        do_get = "first"\n        do_set = "second"\n'
        '    test = 1\n    if test <= 0:\n        name = "get"\n    else:\n        name = "set"\n'
        '    return getattr(Record, "do_" + name)\nresult = _entry()\n',
        (1, 2),
        partial(_query, "sample._entry", ir.IRCallStmt),
        (_facts(True), _facts(False, "first", "second")),
        replace(_NO_BRANCH, trace_partition_mode=_TRACE.UNPARTITIONED),
    ),
    _partition_probe("trace_partition_mode", choices=(_TRACE.UNPARTITIONED, _FIXED)),
    _partition_probe("max_partitions_per_block", choices=(1, 4)),
    *_fixpoint_probes(),
    _combined_probe(
        "max_inline_depth",
        "def leaf(x):\n    return x + 1\ndef hop(x):\n    return leaf(x)\n"
        "def bridge(x):\n    return hop(x)\ndef _entry():\n"
        "    return bridge(6)\nresult = _entry()\n",
        (1, 3),
        _inline_work,
        ((3, 2, 10, _facts(False, 7)), (39, 0, 0, _facts(False, 7))),
    ),
    _combined_probe(
        "interprocedural_slice_mode",
        'def choose(): return ("first", 7)[1 + 0]\ndef entry(): return choose()\nresult=entry()\n',
        (_INTERPROC_MODE.ROOT_SCOPE_ONLY, _INTERPROC_MODE.BOUNDED_INLINE_PLUS_SUMMARIES),
        partial(_query, "sample.entry", ir.IRCallStmt),
        (_facts(True, 7, "first"), _facts(False, 7)),
    ),
    _local_subscript_probe(
        "exception_precision_mode",
        'def _choose():\n    answer = ("started",)\n    try:\n        try:\n            zero = 0\n'
        "            attempted = 7 // zero\n        except ValueError:\n"
        '            answer = ("inner",)\n    except ZeroDivisionError:\n'
        '        answer = ("outer",)\n    return answer[0]\nresult = _choose()\n',
        (_EXCEPTIONS.COARSE_CATCH_ALL, _EXCEPTIONS.TYPED_MRO_EXCEPTION_ROUTING),
        observe=partial(_query, "sample._choose", ir.IRLoadSubscr),
        expected=(_facts(True), _facts(False, "outer")),
    ),
)


def _measure_probe(probe: OptionDifferentialProbe, directory: str, choice: _Choice) -> _Measured:
    opts = replace(probe.settings, **{probe.option: choice})
    local = opts if isinstance(opts, options.AbstractInterpOptions) else None
    output = DemandDrivenOrchestrator().run_project(
        directory,
        enable_global_base=probe.global_base,
        enable_local_refine=local is not None or probe.backfill,
        enable_smt=False, enable_backfill=probe.backfill,
        pointer_opts=opts if isinstance(opts, options.PointerAnalysisOptions) else _POINTER,
        ai_opts=local or _LOCAL,
        max_refinement_queries=24, max_slice_stmts=probe.max_slice_stmts,
    )
    return None if output.syntax_residuals else probe.observe(output)


def _run(probe: OptionDifferentialProbe) -> OptionDifferentialEvidence:
    try:
        with TemporaryDirectory(prefix="pythonstan-config-") as directory:
            Path(directory, "sample.py").write_text(probe.source, encoding="utf-8")
            low, high = [_measure_probe(probe, directory, choice) for choice in probe.choices]
    except (OSError, RuntimeError, ValueError, StopIteration) as error:
        return OptionDifferentialEvidence(probe.option, reason=type(error).__name__)
    changed = low is not None and high is not None and low != high
    verified = changed and (low, high) == probe.expected
    reason = "" if verified else "Expected production differential was not observed"
    return OptionDifferentialEvidence(probe.option, low, high, verified, reason)


def verify_all_options_differential() -> ConfigTruthReport:
    """Run paired production sessions and fail closed on missing or inert probes."""
    probes = {probe.option: probe for probe in _PROBES}
    names = (*fields(options.PointerAnalysisOptions), *fields(options.AbstractInterpOptions))
    evidence = tuple(
        _run(probes[field.name]) if field.name in probes else _unmeasured(field.name)
        for field in names
    )
    missing = tuple(item.option for item in evidence if not item.verified)
    return ConfigTruthReport(len(evidence), len(evidence) - len(missing), missing, evidence)
