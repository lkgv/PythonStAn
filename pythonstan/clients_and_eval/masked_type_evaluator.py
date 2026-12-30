"""Harvest PEP-484 annotations as held-out ground truth and evaluate masked predictions."""

from __future__ import annotations

import ast
import builtins
import hashlib
import os
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

from pythonstan.clients_and_eval.type_inference_client import NormalizedTypeRecord, canonical_runtime_type_name
from pythonstan.frontend.ast_loader import LoadedSourceFile
from pythonstan.frontend.symbol_index import resolve_relative_qualname

_Coordinate = tuple[str, str, str]
_TEST_SEGMENTS: Final = frozenset(("tests", "test", "conftest"))
_EXCLUDED_DIRS: Final = frozenset((".git", ".hg", ".venv", "venv", "__pycache__", "node_modules", "build", "dist", ".tox"))
_TYPING_MODS: Final = frozenset(("typing", "typing_extensions", "collections.abc", "builtins", "types"))
_TRIVIAL_TAILS: Final = frozenset(("Any", "object", "Top", "NoReturn", "Never", "TypeVar", "ParamSpec", "TypeVarTuple", "TypeAlias"))
_TRIVIAL_CANON: Final = frozenset(("Any", "typing.Any", "typing_extensions.Any", "object", "builtins.object", "Top"))
_TVAR_CALLS: Final = frozenset(("TypeVar", "ParamSpec", "TypeVarTuple"))
_UNWRAP_TAILS: Final = frozenset(("Annotated", "Final", "ClassVar", "InitVar", "Required", "NotRequired", "ReadOnly"))
_CONTAINERS: Final = MappingProxyType({
    **dict.fromkeys(("list", "List", "Sequence", "MutableSequence"), "builtins.list"),
    **dict.fromkeys(("dict", "Dict", "Mapping", "MutableMapping"), "builtins.dict"),
    **dict.fromkeys(("tuple", "Tuple"), "builtins.tuple"), **dict.fromkeys(("type", "Type"), "builtins.type"),
    **dict.fromkeys(("set", "Set", "AbstractSet", "MutableSet"), "builtins.set"),
    **dict.fromkeys(("frozenset", "FrozenSet"), "builtins.frozenset"),
    **dict.fromkeys(("Coroutine", "Awaitable"), "typing.Coroutine"),
    **dict.fromkeys(("MappingView", "KeysView", "ValuesView", "ItemsView"), "collections.abc.MappingView"),
    "Callable": "typing.Callable", "Generator": "builtins.generator", "AsyncGenerator": "builtins.async_generator",
    "Iterator": "collections.abc.Iterator", "Iterable": "collections.abc.Iterable",
})
_SPECIAL_TAILS: Final = MappingProxyType({"None": "NoneType", "NoneType": "NoneType", **dict.fromkeys(_TRIVIAL_TAILS, "Any"), **_CONTAINERS})
_ITERATOR_SUBS: Final = frozenset(("builtins.generator", "collections.abc.Iterator"))
_ITERABLE_SUBS: Final = frozenset(("builtins.list", "builtins.tuple", "builtins.set", "builtins.frozenset", "builtins.dict", "builtins.str", "builtins.bytes", "builtins.range", "builtins.generator", "collections.abc.Iterator", "collections.abc.Iterable"))
_ZERO_METRICS: Final = MappingProxyType({"base_type_recall": 0.0, "exact_narrow_match_rate": 0.0, "non_trivial_coverage": 0.0, "mean_type_set_width": 0.0, "evaluated_sites": 0.0})

@dataclass(frozen=True, slots=True)
class MaskedAnnotationBenchmark:
    """AST-stripped project files paired with normalized held-out PEP-484 type labels."""
    masked_files: tuple[LoadedSourceFile, ...]
    ground_truth: Mapping[tuple[str, str, str], frozenset[str]]
    total_annotations: int

@dataclass(frozen=True, slots=True)
class _ModuleSymbols:
    module_qualname: str
    imports: Mapping[str, str]
    local_classes: Mapping[str, str]
    typevars: frozenset[str]

def _is_test_module(loaded: LoadedSourceFile) -> bool:
    for seg in (*loaded.module_qualname.split("."), Path(loaded.file_path).stem):
        if seg in _TEST_SEGMENTS or seg.startswith("test_") or seg.endswith("_test"):
            return True
    return False
def _dotted_name(node: ast.AST) -> str | None:
    parts, cur = list[str](), node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    return ".".join(reversed((*parts, cur.id))) if isinstance(cur, ast.Name) else None
def _nested_scope(parent: str, parent_is_fn: bool, name: str) -> str:
    return name if parent == "<module>" else f"{parent}{'.<locals>.' if parent_is_fn else '.'}{name}"
def _collect_import_stmt(stmt: ast.stmt, mod: str, is_pkg: bool, out: dict[str, str]) -> None:
    if isinstance(stmt, ast.Import):
        for alias in stmt.names:
            root = alias.name.partition(".")[0]
            out[alias.asname or root] = alias.name if alias.asname else root
    elif isinstance(stmt, ast.ImportFrom):
        base = resolve_relative_qualname(mod, is_pkg, stmt.module, stmt.level)
        for alias in stmt.names if base else ():
            if alias.name != "*":
                out[alias.asname or alias.name] = f"{base}.{alias.name}"
def _record_typevar_node(node: ast.AST, typevars: set[str]) -> None:
    for param in getattr(node, "type_params", ()):
        if isinstance(name := getattr(param, "name", None), str):
            typevars.add(name)
    if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
        if (_dotted_name(node.value.func) or "").rsplit(".", 1)[-1] in _TVAR_CALLS:
            typevars.update(t.id for t in node.targets if isinstance(t, ast.Name))
def _build_module_symbols(loaded: LoadedSourceFile) -> _ModuleSymbols:
    mod, is_pkg, imports = loaded.module_qualname, Path(loaded.file_path).name == "__init__.py", dict[str, str]()
    for stmt in loaded.ast_tree.body:
        _collect_import_stmt(stmt, mod, is_pkg, imports)
        if isinstance(stmt, ast.If):
            for child in (*stmt.body, *stmt.orelse):
                _collect_import_stmt(child, mod, is_pkg, imports)
    classes, typevars, stack = dict[str, str](), set[str](), [(loaded.ast_tree, "")]
    while stack:
        node, prefix = stack.pop()
        _record_typevar_node(node, typevars)
        if isinstance(node, ast.ClassDef):
            rel = f"{prefix}.{node.name}" if prefix else node.name
            classes[rel] = f"{mod}.{rel}"
            classes.setdefault(node.name, f"{mod}.{node.name}")
            stack.extend((c, rel) for c in reversed(node.body))
        elif isinstance(node, ast.Module):
            stack.extend((c, "") for c in reversed(node.body))
    return _ModuleSymbols(mod, imports, classes, frozenset(typevars))

def _is_typevar_name(name: str, typevars: frozenset[str]) -> bool:
    if name in typevars or name.endswith(("_co", "_contra")):
        return True
    s = name[1:] if name.startswith("_") else name
    return len(s) == 1 and s.isupper()
def _split_top_level(text: str, sep: str) -> list[str]:
    parts, depth, start = list[str](), 0, 0
    for idx, ch in enumerate(text):
        depth += (ch == "[") - (ch == "]")
        if depth == 0 and text[idx : idx + len(sep)] == sep:
            parts.append(text[start:idx])
            start = idx + len(sep)
    parts.append(text[start:])
    return parts
def _norm_union_arg(inner: str) -> str | None:
    parts = [_normalize_type_label(p.strip()) for p in _split_top_level(inner, "|") if p.strip()]
    bad = not parts or bool((_TRIVIAL_CANON | _S9_STRIPPED) & set(parts))
    return None if bad else " | ".join(sorted(set(parts)))
def _normalize_generic_inner(inner: str) -> str | None:
    slots = _split_top_level(inner, ",")
    if len(slots) <= 1:
        return _norm_union_arg(inner)
    norm_slots = [_normalize_generic_inner(s.strip()) for s in slots]
    return ", ".join(s for s in norm_slots if s) if all(norm_slots) else None
def _normalize_type_label(name: str) -> str:
    raw_head, bracket, tail_part = name.strip().partition("[")
    base = raw_head.replace(":", ".").strip()
    mod_prefix, dot, tail = base.rpartition(".")
    head = _CONTAINERS[tail] if ((not dot or mod_prefix in _TYPING_MODS) and tail in _CONTAINERS) else canonical_runtime_type_name(base)
    if bracket == "[" and tail_part.endswith("]"):
        norm_inner = _normalize_generic_inner(tail_part[:-1].strip())
        if norm_inner:
            return f"{head}[{norm_inner}]"
    return head
def _resolve_bare_name(head: str, ctx: _ModuleSymbols, cls_name: str) -> str:
    if head == "Self":
        return f"{ctx.module_qualname}.{cls_name}" if cls_name else "Any"
    if head in ctx.typevars:
        return "Any"
    if head in ctx.local_classes:
        return ctx.local_classes[head]
    if head in ctx.imports:
        return _resolve_qualified_name(ctx.imports[head], ctx, cls_name)
    if _is_typevar_name(head, ctx.typevars):
        return "Any"
    if (special := _SPECIAL_TAILS.get(head)) is not None:
        return special
    return f"builtins.{head}" if isinstance(getattr(builtins, head, None), type) else canonical_runtime_type_name(head)
def _resolve_qualified_name(raw: str, ctx: _ModuleSymbols, cls_name: str) -> str:
    if raw in ctx.local_classes:
        return ctx.local_classes[raw]
    head, dot, rest = raw.partition(".")
    if not dot:
        return _resolve_bare_name(head, ctx, cls_name)
    full = f"{ctx.imports.get(head) or ctx.local_classes.get(head) or head}.{rest}"
    mod_prefix, _, tail = full.rpartition(".")
    if mod_prefix not in _TYPING_MODS:
        return canonical_runtime_type_name(full)
    if tail == "Self":
        return f"{ctx.module_qualname}.{cls_name}" if cls_name else "Any"
    return _SPECIAL_TAILS.get(tail) or canonical_runtime_type_name(full)

def _literal_types(items: Sequence[ast.expr]) -> frozenset[str]:
    found: set[str] = set()
    for item in items:
        target = item.operand if isinstance(item, ast.UnaryOp) else item
        if isinstance(target, ast.Constant):
            val = target.value
            if val is None or isinstance(val, (bool, int, float, str, bytes)):
                found.add("NoneType" if val is None else ("builtins.bool" if isinstance(val, bool) else f"builtins.{type(val).__name__}"))
    return frozenset(found)
def _eval_union(items: Sequence[ast.expr], ctx: _ModuleSymbols, cls_name: str, depth: int) -> tuple[frozenset[str], bool]:
    merged: set[str] = set()
    for item in items:
        part, trivial = _eval_type_expr(item, ctx, cls_name, depth + 1)
        if trivial:
            return frozenset(), True
        merged.update(part)
    return frozenset(merged), not merged
def _eval_subscript(node: ast.Subscript, ctx: _ModuleSymbols, cls_name: str, depth: int) -> tuple[frozenset[str], bool]:
    tail = (_dotted_name(node.value) or "").rsplit(".", 1)[-1]
    args = node.slice.elts if isinstance(node.slice, ast.Tuple) else (node.slice,)
    if not args:
        return _eval_type_expr(node.value, ctx, cls_name, depth + 1)
    if tail == "Optional":
        inner, trivial = _eval_type_expr(args[0], ctx, cls_name, depth + 1)
        return (frozenset(), True) if (trivial or not inner) else (inner | {"NoneType"}, False)
    if tail == "Union":
        return _eval_union(args, ctx, cls_name, depth)
    if tail == "Literal":
        lits = _literal_types(args)
        return lits, not lits
    return _eval_type_expr(args[0] if tail in _UNWRAP_TAILS else node.value, ctx, cls_name, depth + 1)
def _eval_constant_expr(node: ast.Constant, ctx: _ModuleSymbols, cls_name: str, depth: int) -> tuple[frozenset[str], bool]:
    if node.value is None:
        return frozenset({"NoneType"}), False
    if not isinstance(node.value, str):
        return frozenset(), True
    try:
        parsed = ast.parse(node.value, mode="eval").body
    except (SyntaxError, ValueError):
        return frozenset(), True
    return _eval_type_expr(parsed, ctx, cls_name, depth + 1)
def _eval_type_expr(expr: ast.expr, ctx: _ModuleSymbols, cls_name: str, depth: int = 0) -> tuple[frozenset[str], bool]:
    if depth > 12:
        return frozenset(), True
    if isinstance(expr, ast.Constant):
        return _eval_constant_expr(expr, ctx, cls_name, depth)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        return _eval_union((expr.left, expr.right), ctx, cls_name, depth)
    if isinstance(expr, ast.Subscript):
        return _eval_subscript(expr, ctx, cls_name, depth)
    dotted = _dotted_name(expr)
    if dotted is None or dotted.rsplit(".", 1)[-1] in ("Final", "ClassVar"):
        return frozenset(), True
    resolved = _resolve_qualified_name(dotted, ctx, cls_name)
    return (frozenset(), True) if (resolved in _TRIVIAL_CANON or resolved in _TRIVIAL_TAILS) else (frozenset({resolved}), False)

def _record_annotation(
    truth: dict[_Coordinate, set[str]], coord: _Coordinate, expr: ast.expr | None,
    ctx: _ModuleSymbols, cls_name: str, fixed: str | None = None,
) -> None:
    if expr is not None:
        parsed, trivial = _eval_type_expr(expr, ctx, cls_name)
        cleaned = parsed - _TRIVIAL_CANON
        if not trivial and cleaned:
            truth.setdefault(coord, set()).update((fixed,) if fixed else cleaned)
def _harvest_fn(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, fn_scope: str, cls_name: str,
    ctx: _ModuleSymbols, truth: dict[_Coordinate, set[str]],
) -> None:
    mod = ctx.module_qualname
    for idx, arg in enumerate((*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs)):
        is_self = idx == 0 and bool(cls_name) and arg.arg in ("self", "cls")
        if is_self and (_dotted_name(arg.annotation or fn) or "").rsplit(".", 1)[-1] == "Self":
            continue
        _record_annotation(truth, (mod, fn_scope, arg.arg), arg.annotation, ctx, cls_name)
    for extra, runtime in ((fn.args.vararg, "builtins.tuple"), (fn.args.kwarg, "builtins.dict")):
        if extra is not None:
            _record_annotation(truth, (mod, fn_scope, extra.arg), extra.annotation, ctx, cls_name, runtime)
    _record_annotation(truth, (mod, fn_scope, "<return>"), fn.returns, ctx, cls_name)
def _ann_location(target: ast.expr) -> str | None:
    if isinstance(target, ast.Name):
        return target.id
    return f"{target.value.id}.{target.attr}" if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)) else None
def _step_harvest_node(
    node: ast.AST, scope: str, in_fn: bool, cls_name: str, ctx: _ModuleSymbols, truth: dict[_Coordinate, set[str]]
) -> tuple[Sequence[ast.AST], str, bool, str]:
    if isinstance(node, ast.If) and (_dotted_name(node.test) or "").rsplit(".", 1)[-1] == "TYPE_CHECKING":
        return node.orelse, scope, in_fn, cls_name
    if isinstance(node, ast.ClassDef):
        ncls = f"{cls_name}.{node.name}" if (cls_name and not in_fn) else node.name
        return node.body, _nested_scope(scope, in_fn, node.name), False, ncls
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        fscope = _nested_scope(scope, in_fn, node.name)
        _harvest_fn(node, fscope, cls_name, ctx, truth)
        return node.body, fscope, True, cls_name
    if isinstance(node, ast.AnnAssign) and (loc := _ann_location(node.target)):
        _record_annotation(truth, (ctx.module_qualname, scope, loc), node.annotation, ctx, cls_name)
    return tuple(ast.iter_child_nodes(node)), scope, in_fn, cls_name

class _AnnotationStripper(ast.NodeTransformer):
    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.stmt:
        self.generic_visit(node)
        stmt = ast.Pass() if node.value is None else ast.Assign(targets=[node.target], value=node.value, type_comment=None)
        return ast.copy_location(stmt, node)
    def generic_visit(self, node: ast.AST) -> ast.AST:
        if isinstance(node, ast.arg):
            node.annotation = None
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            node.returns = None
        if hasattr(node, "type_comment"):
            setattr(node, "type_comment", None)
        return super().generic_visit(node)

def _strip_file_annotations(loaded: LoadedSourceFile) -> LoadedSourceFile:
    stripped = _AnnotationStripper().visit(ast.parse(loaded.source_code, filename=loaded.file_path))
    assert isinstance(stripped, ast.Module)
    ast.fix_missing_locations(stripped)
    unparsed = ast.unparse(stripped)
    masked_src = f"{unparsed}\n" if unparsed else ""
    digest = hashlib.sha256(masked_src.encode("utf-8")).hexdigest()
    return LoadedSourceFile(loaded.file_path, loaded.module_qualname, masked_src, digest, ast.parse(masked_src, filename=loaded.file_path))

def extract_and_mask_pep484_annotations(files: Sequence[LoadedSourceFile]) -> MaskedAnnotationBenchmark:
    """Harvest non-trivial parameter, return (<return>), and class/instance attribute PEP-484
    annotations from non-test project modules, normalize to canonical_runtime_type_name, and return
    AST-stripped source copies so neither TCB nor ClueExtractor/Pure-LLM sees the held-out labels."""
    raw_truth, masked = dict[_Coordinate, set[str]](), list[LoadedSourceFile]()
    for loaded in files:
        if not _is_test_module(loaded):
            ctx, stack = _build_module_symbols(loaded), [(loaded.ast_tree, "<module>", False, "")]
            while stack:
                node, scope, in_fn, cls_name = stack.pop()
                kids, nscope, nfn, ncls = _step_harvest_node(node, scope, in_fn, cls_name, ctx, raw_truth)
                stack.extend((child, nscope, nfn, ncls) for child in reversed(kids))
        masked.append(_strip_file_annotations(loaded))
    frozen = {coord: frozenset(vals) for coord, vals in sorted(raw_truth.items()) if vals}
    return MaskedAnnotationBenchmark(tuple(masked), frozen, len(frozen))

def write_masked_project_tree(root: Path, masked_files: Sequence[LoadedSourceFile], dst_dir: Path) -> Path:
    """Materialize a zero-leakage project directory replacing masked Python sources."""
    src_root, out_root = Path(root).resolve(), Path(dst_dir).resolve()
    replacements = {Path(mf.file_path).resolve(): mf.source_code for mf in masked_files}
    for dirpath, dirs, filenames in os.walk(src_root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in _EXCLUDED_DIRS and not d.startswith(".")]
        for fname in filenames:
            src = Path(dirpath) / fname
            if not src.is_symlink():
                dst, resolved = out_root / src.relative_to(src_root), src.resolve()
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(replacements[resolved], encoding="utf-8") if resolved in replacements else dst.write_bytes(src.read_bytes())
    return out_root

def _base_head(label: str) -> str:
    return label.partition("[")[0]
def _satisfies(pred_type: str, truth_type: str) -> bool:
    if pred_type == truth_type:
        return True
    p_base = _base_head(pred_type)
    if "[" not in truth_type and p_base == truth_type:
        return True
    return (p_base in _ITERATOR_SUBS) if truth_type == "collections.abc.Iterator" else (truth_type == "collections.abc.Iterable" and p_base in _ITERABLE_SUBS)
_S9_STRIPPED: frozenset[str] = frozenset({
    "Any", "typing.Any", "typing_extensions.Any", "Unknown", "nothing", "object", "builtins.object", "Top",
})
def _clean_type_set(labels: Iterable[str]) -> set[str]:
    out: set[str] = set()
    for raw in labels:
        s = raw.strip()
        if not s or s in _S9_STRIPPED:
            continue
        norm = _normalize_type_label(s)
        if norm and norm not in _TRIVIAL_CANON and norm not in _S9_STRIPPED:
            out.add(norm)
    return out
def _is_sound_subset_match(pred: set[str], truth: set[str]) -> bool:
    if not pred:
        return False
    if pred == truth:
        return True
    return bool(truth) and all(any(_satisfies(p, g) for g in truth) for p in pred)
def _is_partial_base_match(pred: set[str], truth: set[str], subset_ok: bool) -> bool:
    if not pred:
        return False
    if subset_ok or any(_satisfies(p, g) for p in pred for g in truth):
        return True
    return bool({_base_head(p) for p in pred} & {_base_head(g) for g in truth})
def _index_predictions(records: Sequence[NormalizedTypeRecord]) -> tuple[dict[_Coordinate, set[str]], dict[_Coordinate, set[str]]]:
    direct, cls_attrs = dict[_Coordinate, set[str]](), dict[_Coordinate, set[str]]()
    for rec in records:
        cleaned = _clean_type_set(rec.inferred_types)
        direct.setdefault((rec.module, rec.lexical_scope, rec.var_location), set()).update(cleaned)
        if rec.var_location.startswith(("self.", "cls.")) and "." in rec.lexical_scope:
            cls_attrs.setdefault((rec.module, rec.lexical_scope.rpartition(".")[0], rec.var_location.partition(".")[2]), set()).update(cleaned)
        elif rec.lexical_scope == "<module>" and "." in rec.var_location:
            cls_scope, _, attr = rec.var_location.rpartition(".")
            cls_attrs.setdefault((rec.module, cls_scope, attr), set()).update(cleaned)
    return direct, cls_attrs
def _is_narrow_match(pred: set[str], truth: set[str]) -> bool:
    if not pred or len(pred) > len(truth) + 1:
        return False
    non_none = [p for p in pred if p != "NoneType"]
    has_core = any(any(_satisfies(p, g) for g in truth) for p in non_none) if non_none else ("NoneType" in truth)
    return has_core and all(any(_satisfies(p, g) for g in truth) for p in non_none)
def _predicted_for_site(coord: _Coordinate, direct: Mapping[_Coordinate, set[str]], cls_attrs: Mapping[_Coordinate, set[str]]) -> set[str]:
    return direct[coord] if coord in direct else (cls_attrs.get(coord, set()) if (coord[1] != "<module>" and "." not in coord[2]) else set())

def _zero_s9_metrics() -> dict[str, float]:
    return dict(_ZERO_METRICS) | {
        "coverage_pct": 0.0, "exact_match_covered": 0.0, "sound_subset_match_covered": 0.0,
        "partial_base_match_covered": 0.0, "overall_exact_recall": 0.0, "overall_base_recall": 0.0,
        "mean_type_width": 0.0,
    }
def _format_s9_metrics(
    n_sites: int, covered: int, width_sum: int, hits: int, total_types: int,
    narrow_hits: int, exact_hits: int, subset_hits: int, base_hits: int,
) -> dict[str, float]:
    denom = covered if covered else 1
    ex_cov = exact_hits / denom if covered else 0.0
    sub_cov = subset_hits / denom if covered else 0.0
    bs_cov = base_hits / denom if covered else 0.0
    assert bs_cov + 1e-12 >= sub_cov and sub_cov + 1e-12 >= ex_cov
    mean_w = width_sum / denom if covered else 0.0
    return {
        "coverage_pct": covered / n_sites, "exact_match_covered": ex_cov,
        "sound_subset_match_covered": sub_cov, "partial_base_match_covered": bs_cov,
        "overall_exact_recall": exact_hits / n_sites, "overall_base_recall": base_hits / n_sites,
        "mean_type_width": mean_w, "base_type_recall": hits / total_types if total_types else 0.0,
        "exact_narrow_match_rate": narrow_hits / n_sites, "non_trivial_coverage": covered / n_sites,
        "mean_type_set_width": mean_w, "evaluated_sites": float(n_sites),
    }
def evaluate_masked_type_predictions(records: Sequence[NormalizedTypeRecord], benchmark: MaskedAnnotationBenchmark) -> dict[str, float]:
    """Compute strictly monotone S9 covered/overall masked type metrics alongside legacy keys."""
    if benchmark.total_annotations == 0 or not benchmark.ground_truth:
        return _zero_s9_metrics()
    direct, cls_attrs = _index_predictions(records)
    hits = total_types = narrow_hits = covered = width_sum = exact_hits = subset_hits = base_hits = 0
    for coord, raw_truth in benchmark.ground_truth.items():
        truth, pred = _clean_type_set(raw_truth), _predicted_for_site(coord, direct, cls_attrs)
        total_types += len(truth)
        hits += sum(1 for g in truth if any(_satisfies(p, g) for p in pred))
        if pred:
            sub_ok = _is_sound_subset_match(pred, truth)
            covered, width_sum = covered + 1, width_sum + len(pred)
            narrow_hits += int(_is_narrow_match(pred, truth))
            exact_hits += int(pred == truth)
            subset_hits += int(sub_ok)
            base_hits += int(_is_partial_base_match(pred, truth, sub_ok))
    return _format_s9_metrics(
        len(benchmark.ground_truth), covered, width_sum, hits, total_types,
        narrow_hits, exact_hits, subset_hits, base_hits,
    )
