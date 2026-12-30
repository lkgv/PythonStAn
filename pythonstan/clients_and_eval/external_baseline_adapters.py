"""Normalize external evaluation formats and load S9 static baseline receipts."""

from __future__ import annotations

import ast
import builtins
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final, Literal, TypeAlias, cast

from pythonstan.clients_and_eval.call_graph_client import NormalizedCallEdge, canonical_call_pair
from pythonstan.clients_and_eval.dynamic_truth_tracer import DynamicTraceBundle
from pythonstan.clients_and_eval.failure_taxonomy import review_candidate_coordinates
from pythonstan.clients_and_eval.type_inference_client import (
    NormalizedTypeRecord,
    canonical_runtime_type_name,
)

_Status: TypeAlias = Literal["OK", "TIMEOUT", "OOM", "INCOMPATIBLE"]
_Tool: TypeAlias = Literal[
    "poto_plus", "potocg", "pycg", "type4py",
    "pycg2", "jarvis", "pysa", "poto", "pytype", "pyright", "pyre",
]
_Evidence: TypeAlias = tuple[tuple[NormalizedTypeRecord, ...], frozenset[NormalizedCallEdge]]
_SUPPORTED_TOOLS: Final = frozenset((
    "poto_plus", "potocg", "pycg", "type4py",
    "pycg2", "jarvis", "pysa", "poto", "pytype", "pyright", "pyre",
))
_VALID_STATUSES: Final = frozenset(("OK", "TIMEOUT", "OOM", "INCOMPATIBLE"))
_NONE_NAMES: Final = frozenset(("None", "NoneType", "builtins.NoneType"))
_SELF_NAMES: Final = frozenset(("Self", "typing.Self", "typing_extensions.Self"))
_STD_TVARS: Final = frozenset(("KT", "VT"))
_CALL_PREFIXES: Final = ("Overload[", "BoundMethod[", "typing.Callable(", "Callable(")
_TRIVIAL_TYPE_LABELS: Final = frozenset((
    "", "?", "Any", "typing.Any", "typing_extensions.Any", "Unknown", "unknown",
    "nothing", "NoReturn", "typing.NoReturn", "typing_extensions.NoReturn",
    "Never", "typing.Never", "typing_extensions.Never", "object", "builtins.object",
    "Top", "Unbound", "Ellipsis", "builtins.ellipsis",
))
_TYPING_PREFIXES: Final = frozenset((
    "typing", "typing_extensions", "collections.abc", "builtins", "types", "_collections_abc",
))
_UNWRAP_TAILS: Final = frozenset((
    "Annotated", "Final", "ClassVar", "InitVar", "Required", "NotRequired", "ReadOnly",
))
_CONTAINER_HEADS: Final = MappingProxyType({
    **dict.fromkeys(("list", "List", "Sequence", "MutableSequence"), "builtins.list"),
    **dict.fromkeys(("dict", "Dict", "Mapping", "MutableMapping"), "builtins.dict"),
    **dict.fromkeys(("tuple", "Tuple"), "builtins.tuple"),
    **dict.fromkeys(("set", "Set", "AbstractSet", "MutableSet"), "builtins.set"),
    **dict.fromkeys(("frozenset", "FrozenSet"), "builtins.frozenset"),
    **dict.fromkeys(("type", "Type"), "builtins.type"),
    **dict.fromkeys(("Coroutine", "Awaitable"), "typing.Coroutine"),
    **dict.fromkeys(("MappingView", "KeysView", "ValuesView", "ItemsView"), "collections.abc.MappingView"),
    "Callable": "typing.Callable", "Generator": "builtins.generator",
    "AsyncGenerator": "builtins.async_generator",
    "Iterator": "collections.abc.Iterator", "Iterable": "collections.abc.Iterable",
})


@dataclass(frozen=True, slots=True)
class ProjectEvalMetrics:
    """One run's timings, resource observations, recall, and safety audit."""

    project_name: str
    loc: int
    preset: str
    status: _Status
    wall_time_sec: float
    stage1_sec: float
    stage2_smt_sec: float
    stage3_llm_sec: float
    peak_rss_mb: float
    llm_tokens_used: int
    cg_recall: float
    type_recall: float
    type_coverage: float
    closed_fn_bugs: int
    open_port_slots: int | None = None
    total_queried_slots: int | None = None
    open_port_ratio: float | None = None
    llm_token_budget: int | None = None
    stage_activation_counters: str | None = None
    stage2_local_sec: float | None = None
    precision_sample: str | None = None


@dataclass(frozen=True, slots=True)
class ToolProvenanceReceipt:
    """Cryptographic digest and version receipt for an external static baseline."""

    tool_name: str
    version: str
    path: str
    sha256_or_commit: str


@dataclass(frozen=True, slots=True)
class CallsiteFanoutSummary:
    """Per-project resolved callsite fanout counts aligned with PythonStAn."""

    total_resolved_callsites: int
    mono_calls: int
    poly_calls: int
    call_edges: int


@dataclass(frozen=True, slots=True)
class ExternalBaselineRunReport:
    """Normalized static evidence, fanout counts, and resource receipts for one external run."""

    project_name: str
    tool_name: str
    status: _Status
    loc: int
    wall_time_sec: float
    cpu_time_sec: float
    peak_rss_mb: float
    edges: frozenset[NormalizedCallEdge]
    edge_pairs: frozenset[tuple[str, str]]
    callsite_targets: tuple[tuple[str, tuple[str, ...]], ...]
    fanout: CallsiteFanoutSummary
    types: tuple[NormalizedTypeRecord, ...]
    receipt: ToolProvenanceReceipt | None = None
    poto_dynamic_exec_count: int = 0
    poto_guarded_file_exec: int = 0
    total_target_sites: int = 0
    covered_site_count: int = 0
    zero_annotation_leakage_verified: bool = False
    error_message: str = ""


def _object(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}

def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []

def _num(value: object, default: float = 0.0) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default

def _int_val(value: object, default: int = 0) -> int:
    return value if type(value) is int else default

def _is_companion(item: str, known: set[str]) -> bool:
    if item.endswith(".__init__"):
        return item[:-9] in known
    return item.endswith(".__new__") and item[:-8] in known

def fold_external_constructor_companions(targets: Iterable[str]) -> tuple[str, ...]:
    """Fold X.__init__ and X.__new__ into class target X at the same callsite."""
    norm = {canonical_call_pair("", item)[1] for item in targets if item}
    return tuple(item for item in sorted(norm) if not _is_companion(item, norm))

def _advance_quote(text: str, idx: int, quote: str) -> tuple[int, str]:
    if text[idx] == "\\":
        return min(len(text), idx + 2), quote
    return idx + 1, ("" if text[idx] == quote else quote)

def _split_top(text: str, sep: str) -> list[str]:
    parts, depth, quote, start, idx = list[str](), 0, "", 0, 0
    deltas = {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}
    while idx < len(text):
        if quote:
            idx, quote = _advance_quote(text, idx, quote)
            continue
        ch = text[idx]
        if ch in ("'", '"'):
            quote = ch
        elif ch in deltas:
            depth = max(0, depth + deltas[ch])
        elif depth == 0 and text.startswith(sep, idx):
            parts.append(text[start:idx].strip())
            idx += len(sep)
            start = idx
            continue
        idx += 1
    parts.append(text[start:].strip())
    return list(filter(None, parts))

def _literal_prim(raw_arg: str) -> str | None:
    token = raw_arg.strip()
    if token in _NONE_NAMES:
        return "NoneType"
    try:
        parsed = ast.literal_eval(token)
    except (ValueError, SyntaxError):
        return None
    if parsed is None:
        return "NoneType"
    if isinstance(parsed, bool):
        return "builtins.bool"
    return f"builtins.{type(parsed).__name__}" if isinstance(parsed, (int, float, str, bytes)) else None

def _is_ignored_type_token(token: str) -> bool:
    if not token or token in _TRIVIAL_TYPE_LABELS or token.startswith("~"):
        return True
    if "." in token or "@" in token:
        return False
    short = token.removeprefix("_")
    return short in _STD_TVARS or (len(short) == 1 and short.isupper()) or token.endswith(("_co", "_contra"))

def _resolve_self_token(token: str, local_module: str, enclosing_class: str) -> tuple[bool, str | None]:
    if "@" in token:
        lhs, _, rhs = token.partition("@")
        target = rhs.strip() or enclosing_class
        out = _resolve_scalar_type(target, local_module, enclosing_class) if lhs == "Self" else None
        return True, (out if target else None)
    if token in _SELF_NAMES:
        qual = f"{local_module}.{enclosing_class}" if local_module else ""
        return True, (qual if enclosing_class else None)
    return False, None

def _resolve_unqualified_scalar(token: str, local_module: str) -> str | None:
    if token in _CONTAINER_HEADS:
        return _CONTAINER_HEADS[token]
    if isinstance(getattr(builtins, token, None), type):
        return None if token == "object" else f"builtins.{token}"
    if local_module and token.isidentifier():
        return f"{local_module}.{token}"
    canon = canonical_runtime_type_name(token)
    return None if canon in _TRIVIAL_TYPE_LABELS else canon

def _resolve_scalar_type(head: str, local_module: str, enclosing_class: str) -> str | None:
    token = head.strip().strip("'\"")
    if _is_ignored_type_token(token):
        return None
    if token in _NONE_NAMES:
        return "NoneType"
    handled_self, self_res = _resolve_self_token(token, local_module, enclosing_class)
    if handled_self:
        return self_res
    mod_prefix, dot, tail = token.rpartition(".")
    if not dot:
        return _resolve_unqualified_scalar(token, local_module)
    if mod_prefix in _TYPING_PREFIXES and tail in _CONTAINER_HEADS:
        return _CONTAINER_HEADS[tail]
    canon = canonical_runtime_type_name(token)
    return None if canon in _TRIVIAL_TYPE_LABELS else canon

def _union_normalized(
    parts: Iterable[str], local_module: str, enclosing_class: str, depth: int
) -> tuple[str, ...]:
    merged: set[str] = set()
    for part in parts:
        merged.update(normalize_poto_plus_type_label(part, local_module, enclosing_class, depth))
    return tuple(sorted(merged))

def _norm_subscript_type(
    head: str, inner: str, local_module: str, enclosing_class: str, depth: int
) -> tuple[str, ...]:
    tail, args = head.rsplit(".", 1)[-1], _split_top(inner, ",")
    if tail == "Union":
        return _union_normalized(args, local_module, enclosing_class, depth + 1)
    if tail == "Optional":
        sub = _union_normalized(args[:1], local_module, enclosing_class, depth + 1)
        return tuple(sorted({*sub, "NoneType"})) if sub else ()
    if tail == "Literal":
        return tuple(sorted(set(filter(None, map(_literal_prim, args)))))
    if tail == "LiteralString":
        return ("builtins.str",)
    if tail in _UNWRAP_TAILS and args:
        return normalize_poto_plus_type_label(args[0], local_module, enclosing_class, depth + 1)
    resolved = _resolve_scalar_type(head, local_module, enclosing_class)
    return (resolved,) if resolved else ()

def _is_callable_sig(text: str) -> bool:
    return text.startswith(_CALL_PREFIXES) or (text.startswith("(") and ") -> " in text)

def normalize_poto_plus_type_label(
    raw_type: str, local_module: str = "", enclosing_class: str = "", _depth: int = 0
) -> tuple[str, ...]:
    """Normalize external static type strings to canonical runtime names under PoTo+ rules."""
    text = raw_type.strip().strip("`\"")
    if _depth > 10 or not text or text in _TRIVIAL_TYPE_LABELS:
        return ()
    if _is_callable_sig(text):
        return ("typing.Callable",)
    union_parts = _split_top(text, "|")
    if len(union_parts) > 1:
        return _union_normalized(union_parts, local_module, enclosing_class, _depth + 1)
    lbrack = text.find("[")
    if lbrack > 0 and text.endswith("]"):
        return _norm_subscript_type(
            text[:lbrack].strip(), text[lbrack + 1 : -1].strip(), local_module, enclosing_class, _depth
        )
    if text.endswith("LiteralString"):
        return ("builtins.str",)
    resolved = _resolve_scalar_type(text, local_module, enclosing_class)
    return (resolved,) if resolved else ()

def _type_names(value: object) -> tuple[str, ...]:
    names: set[str] = set()
    for item in _list(value):
        predictions = _list(item)
        name = predictions[0] if predictions else item
        if isinstance(name, str) and name not in _TRIVIAL_TYPE_LABELS:
            names.add(name)
    return tuple(sorted(names))

def _type4py(data: dict[str, object], module: str) -> Iterator[NormalizedTypeRecord]:
    pending = [(_object(data.get("response", data)), "<module>")]
    while pending:
        row, scope = pending.pop()
        variables = {**_object(row.get("variables_p")), **_object(row.get("params_p"))}
        if "ret_type_p" in row:
            variables["<return>"] = row["ret_type_p"]
        for name, values in variables.items():
            if predictions := _type_names(values):
                yield NormalizedTypeRecord(module, scope, name, predictions, True)
        for child_data in (*_list(row.get("classes")), *_list(row.get("funcs"))):
            child = _object(child_data)
            qualname = child.get("q_name", child.get("name"))
            if isinstance(qualname, str):
                pending.append((child, qualname.removeprefix(module + ".")))

def _exported_types(data: dict[str, object]) -> Iterator[NormalizedTypeRecord]:
    for item in _list(data.get("types")):
        row = _object(item)
        module, scope, loc = row.get("module"), row.get("lexical_scope"), row.get("var_location")
        if isinstance(module, str) and isinstance(scope, str) and isinstance(loc, str):
            yield NormalizedTypeRecord(module, scope, loc, _type_names(row.get("inferred_types")), True)

def _structured_edge(item: object) -> NormalizedCallEdge | None:
    row = _object(item)
    caller, callee = row.get("caller_scope"), row.get("callee_qualname")
    if not (isinstance(caller, str) and isinstance(callee, str)):
        return None
    module = row.get("caller_module", caller.rpartition(".")[0] or caller)
    line = row.get("callsite_line", 0)
    if isinstance(module, str) and type(line) is int and line >= 0:
        return NormalizedCallEdge(module, caller, line, callee, "Exact")
    return None

def _baseline_edges(data: dict[str, object]) -> Iterator[NormalizedCallEdge]:
    if isinstance(data.get("edges"), list):
        for item in _list(data.get("edges")):
            if (edge := _structured_edge(item)) is not None:
                yield edge
        return
    for scope, observed in _object(data.get("call_graph", data)).items():
        mod = scope.rpartition(".")[0] or scope
        for callee in _list(observed):
            if isinstance(callee, str):
                yield NormalizedCallEdge(mod, scope, 0, callee, "Exact")

def adapt_external_baseline_output(tool_name: _Tool, raw_json_path: str) -> _Evidence:
    """Read classic adjacency, Type4Py REST, or S9 external runner JSON exports."""
    if tool_name not in _SUPPORTED_TOOLS:
        raise ValueError(f"Unknown external baseline: {tool_name}")
    path = Path(raw_json_path)
    data = _object(json.loads(path.read_text(encoding="utf-8")))
    if tool_name == "type4py":
        return tuple(sorted(set(_type4py(data, str(data.get("module", path.stem)))))), frozenset()
    return tuple(sorted(set(_exported_types(data)))), frozenset(_baseline_edges(data))

def _parse_receipt(raw: object) -> ToolProvenanceReceipt | None:
    obj = _object(raw)
    vals = (obj.get("tool_name"), obj.get("version"), obj.get("path"), obj.get("sha256_or_commit"))
    if all(isinstance(v, str) and v for v in vals):
        return ToolProvenanceReceipt(str(vals[0]), str(vals[1]), str(vals[2]), str(vals[3]))
    return None

def _parse_callsites_and_fanout(
    data: dict[str, object], edge_pairs: frozenset[tuple[str, str]]
) -> tuple[tuple[tuple[str, tuple[str, ...]], ...], CallsiteFanoutSummary]:
    parsed_sites: list[tuple[str, tuple[str, ...]]] = []
    mono = poly = 0
    for key, val in sorted(_object(data.get("callsite_targets")).items()):
        folded = fold_external_constructor_companions(i for i in _list(val) if isinstance(i, str))
        if folded:
            parsed_sites.append((key, folded))
            mono += int(len(folded) == 1)
            poly += int(len(folded) > 1)
    summary_obj = _object(data.get("fanout_summary"))
    if not parsed_sites and summary_obj:
        mono, poly = _int_val(summary_obj.get("mono_calls")), _int_val(summary_obj.get("poly_calls"))
    return tuple(parsed_sites), CallsiteFanoutSummary(mono + poly, mono, poly, len(edge_pairs))

def load_external_baseline_report(raw_json_path: str | Path) -> ExternalBaselineRunReport:
    """Statically parse one normalized JSON file emitted by benchmark/external_runners/."""
    path = Path(raw_json_path)
    data = _object(json.loads(path.read_text(encoding="utf-8")))
    raw_st = data.get("status", "OK")
    status = cast("_Status", raw_st) if raw_st in _VALID_STATUSES else "INCOMPATIBLE"
    edges = frozenset(_baseline_edges(data))
    pairs = frozenset(canonical_call_pair(e.caller_scope, e.callee_qualname) for e in edges)
    types = tuple(sorted(set(_exported_types(data))))
    sites, fanout = _parse_callsites_and_fanout(data, pairs)
    covered = sum(1 for rec in types if rec.inferred_types)
    return ExternalBaselineRunReport(
        project_name=str(data.get("project_name") or path.stem),
        tool_name=str(data.get("tool_name") or "unknown"),
        status=status,
        loc=_int_val(data.get("loc")),
        wall_time_sec=_num(data.get("wall_time_sec")),
        cpu_time_sec=_num(data.get("cpu_time_sec")),
        peak_rss_mb=_num(data.get("peak_rss_mb")),
        edges=edges, edge_pairs=pairs, callsite_targets=sites, fanout=fanout, types=types,
        receipt=_parse_receipt(data.get("tool_receipt")),
        poto_dynamic_exec_count=_int_val(data.get("poto_dynamic_exec_count")),
        poto_guarded_file_exec=_int_val(data.get("poto_guarded_file_exec")),
        total_target_sites=_int_val(data.get("total_target_sites"), len(types)),
        covered_site_count=_int_val(data.get("covered_site_count"), covered),
        zero_annotation_leakage_verified=bool(data.get("zero_annotation_leakage_verified", False)),
        error_message=str(data.get("error_message") or ""),
    )

def load_external_cohort_reports(
    results_dir: str | Path, tool_name: str | None = None
) -> tuple[ExternalBaselineRunReport, ...]:
    """Load all normalized external baseline JSON reports from a directory in deterministic order."""
    base = Path(results_dir)
    if not base.is_dir():
        return ()
    reports: list[ExternalBaselineRunReport] = []
    for json_file in sorted(base.rglob("*.json")):
        if not json_file.name.startswith("_"):
            report = load_external_baseline_report(json_file)
            if tool_name is None or report.tool_name == tool_name:
                reports.append(report)
    return tuple(reports)

def export_manual_precision_sample_cards(
    static_edges: frozenset[NormalizedCallEdge],
    truth: DynamicTraceBundle,
    sample_size: int = 100,
    seed: int = 42,
) -> str:
    """Draw unobserved polymorphic hypotheses without changing global RNG state."""
    selected = review_candidate_coordinates(static_edges, truth.observed_edges, sample_size, seed)
    lines = ["| Caller | Line | Callee | Reviewer A | Reviewer B |", "| --- | ---: | --- | --- | --- |"]
    for caller, line, callee in selected:
        names = [value.replace("|", r"\|").replace("\n", " ") for value in (caller, callee)]
        lines.append(f"| {names[0]} | {line} | {names[1]} | | |")
    return "\n".join(lines) + "\n"
