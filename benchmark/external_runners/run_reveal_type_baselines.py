#!/usr/bin/env python3
"""Zero-leakage masked PEP-484 `reveal_type` pipeline for Pytype, Pyright, and Pyre."""

from __future__ import annotations

import argparse
import ast
import builtins
import copy
import json
import os
import re
import shutil
import sys
import tempfile
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from benchmark.external_runners.common import (
    CommandResult,
    DEFAULT_MAX_RSS_MB,
    DEFAULT_TIMEOUT_SEC,
    PYRE_TYPESHED_DEFAULT,
    ProjectSymbolMap,
    build_project_symbol_map,
    collect_tool_receipt,
    discover_project_py_files,
    normalize_project_qualname,
    run_monitored_command,
    write_normalized_baseline_json,
)
from pythonstan.clients_and_eval.masked_type_evaluator import (
    MaskedAnnotationBenchmark,
    evaluate_masked_type_predictions,
    extract_and_mask_pep484_annotations,
    write_masked_project_tree,
)
from pythonstan.clients_and_eval.type_inference_client import (
    NormalizedTypeRecord,
    canonical_runtime_type_name,
)
from pythonstan.frontend.ast_loader import LoadedSourceFile, load_python_ast
from pythonstan.frontend.symbol_index import module_qualname_from_path
from pythonstan.tcb_core.errors import FrontendSyntaxIsolationError

SiteCoord = tuple[str, str, str]

_TRIVIAL_TYPE_NAMES: Final = frozenset(
    {
        "",
        "?",
        "Any",
        "typing.Any",
        "typing_extensions.Any",
        "Unknown",
        "unknown",
        "nothing",
        "NoReturn",
        "typing.NoReturn",
        "typing_extensions.NoReturn",
        "Never",
        "typing.Never",
        "typing_extensions.Never",
        "object",
        "builtins.object",
        "Top",
        "Unbound",
        "Ellipsis",
        "builtins.ellipsis",
    }
)

_CONTAINER_CANON: Final[dict[str, str]] = {
    "list": "builtins.list",
    "List": "builtins.list",
    "Sequence": "builtins.list",
    "MutableSequence": "builtins.list",
    "dict": "builtins.dict",
    "Dict": "builtins.dict",
    "Mapping": "builtins.dict",
    "MutableMapping": "builtins.dict",
    "tuple": "builtins.tuple",
    "Tuple": "builtins.tuple",
    "set": "builtins.set",
    "Set": "builtins.set",
    "AbstractSet": "builtins.set",
    "MutableSet": "builtins.set",
    "frozenset": "builtins.frozenset",
    "FrozenSet": "builtins.frozenset",
    "type": "builtins.type",
    "Type": "builtins.type",
    "Callable": "typing.Callable",
    "Coroutine": "typing.Coroutine",
    "Awaitable": "typing.Coroutine",
    "Generator": "builtins.generator",
    "AsyncGenerator": "builtins.async_generator",
    "Iterator": "collections.abc.Iterator",
    "Iterable": "collections.abc.Iterable",
    "MappingView": "collections.abc.MappingView",
    "KeysView": "collections.abc.MappingView",
    "ValuesView": "collections.abc.MappingView",
    "ItemsView": "collections.abc.MappingView",
}

_TYPING_PREFIXES: Final = frozenset(
    {"typing", "typing_extensions", "collections.abc", "builtins", "types", "_collections_abc"}
)

_UNWRAP_WRAPPERS: Final = frozenset(
    {"Annotated", "Final", "ClassVar", "InitVar", "Required", "NotRequired", "ReadOnly"}
)

_RT_TAG_RE: Final = re.compile(r"(?:_[A-Za-z0-9_]+)?___rt_(?P<idx>\d+)\b")
_PYTYPE_DIAG_RE: Final = re.compile(
    r"^(?P<file>.+?):(?P<line>\d+)(?::\d+)?:\s*(?:error|warning):\s*(?:in\s+[^:]+:\s*)?(?P<typ>.+?)\s*\[reveal-type\]\s*$"
)
_PYRE_DIAG_RE: Final = re.compile(
    r"Revealed type \[-1\]: Revealed type for `(?P<var>[^`]+)` is `(?P<typ>[^`]+)`\."
)
_PYRIGHT_MSG_RE: Final = re.compile(
    r'Type of "(?P<var>[^"]+)" is "(?P<typ>.+)"', re.DOTALL
)


@dataclass(frozen=True, slots=True)
class InstrumentedProjectPlan:
    """Zero-leakage masked project metadata and site index mapping."""

    sites: tuple[SiteCoord, ...]
    site_enclosing_class: dict[int, str]
    instrumented_files: tuple[str, ...]
    instrumented_site_count: int
    zero_leakage_verified: bool


def verify_zero_annotation_leakage(masked_root: Path) -> bool:
    """Assert 0 surviving PEP-484 annotations or type comments across all masked Python files."""
    for fp in discover_project_py_files(str(masked_root)):
        src = Path(fp).read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(src, filename=fp, type_comments=True)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.AnnAssign):
                return False
            if isinstance(node, ast.arg) and node.annotation is not None:
                return False
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
                return False
            if getattr(node, "type_comment", None) is not None:
                return False
    return True


def _make_probe_stmts(idx: int, value_expr: ast.expr) -> list[ast.stmt]:
    tag = f"___rt_{idx}"
    assign = ast.Assign(
        targets=[ast.Name(id=tag, ctx=ast.Store())],
        value=copy.deepcopy(value_expr),
        type_comment=None,
    )
    call = ast.Expr(
        value=ast.Call(
            func=ast.Name(id="reveal_type", ctx=ast.Load()),
            args=[ast.Name(id=tag, ctx=ast.Load())],
            keywords=[],
        )
    )
    return [assign, call]


def _loc_to_expr(var_location: str) -> ast.expr | None:
    if "." not in var_location:
        return ast.Name(id=var_location, ctx=ast.Load()) if var_location.isidentifier() else None
    base, _, attr = var_location.partition(".")
    if base.isidentifier() and attr.isidentifier() and "." not in attr:
        return ast.Attribute(
            value=ast.Name(id=base, ctx=ast.Load()),
            attr=attr,
            ctx=ast.Load(),
        )
    return None


def _target_matches_var(target: ast.expr, var_location: str) -> bool:
    if isinstance(target, ast.Name):
        return target.id == var_location
    if (
        isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name)
        and f"{target.value.id}.{target.attr}" == var_location
    ):
        return True
    if isinstance(target, (ast.Tuple, ast.List)):
        return any(_target_matches_var(elt, var_location) for elt in target.elts)
    if isinstance(target, ast.Starred):
        return _target_matches_var(target.value, var_location)
    return False


def _stmt_assigns_var(stmt: ast.stmt, var_location: str) -> bool:
    if isinstance(stmt, ast.Assign):
        return any(_target_matches_var(t, var_location) for t in stmt.targets)
    if isinstance(stmt, ast.AugAssign):
        return _target_matches_var(stmt.target, var_location)
    if isinstance(stmt, ast.AnnAssign):
        return _target_matches_var(stmt.target, var_location) and stmt.value is not None
    return False


def _has_own_yield(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    stack: list[ast.AST] = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(node, (ast.Yield, ast.YieldFrom)):
            return True
        stack.extend(ast.iter_child_nodes(node))
    return False


def _definitely_terminates(stmts: Sequence[ast.stmt]) -> bool:
    for stmt in stmts:
        if isinstance(stmt, (ast.Return, ast.Raise)):
            return True
        if isinstance(stmt, ast.If):
            if _definitely_terminates(stmt.body) and _definitely_terminates(stmt.orelse):
                return True
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            if _definitely_terminates(stmt.body):
                return True
        elif isinstance(stmt, ast.Try):
            body_done = _definitely_terminates(stmt.body) and all(
                _definitely_terminates(h.body) for h in stmt.handlers
            )
            if body_done or _definitely_terminates(stmt.finalbody):
                return True
    return False


def _inject_var_probes_in_block(
    stmts: list[ast.stmt], var_probes: Mapping[str, Sequence[int]]
) -> tuple[list[ast.stmt], set[int]]:
    """Insert reveal_type probes immediately after assignments within the same lexical scope."""
    out: list[ast.stmt] = []
    fired: set[int] = set()
    for stmt in stmts:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(stmt)
            continue
        if isinstance(stmt, ast.If):
            stmt.body, f1 = _inject_var_probes_in_block(stmt.body, var_probes)
            stmt.orelse, f2 = _inject_var_probes_in_block(stmt.orelse, var_probes)
            fired |= f1 | f2
            out.append(stmt)
            continue
        if isinstance(stmt, (ast.For, ast.AsyncFor)):
            # Also check loop variable binding at top of loop body
            head_probes: list[ast.stmt] = []
            for vloc, idxs in var_probes.items():
                if _target_matches_var(stmt.target, vloc) and (expr := _loc_to_expr(vloc)) is not None:
                    for idx in idxs:
                        head_probes.extend(_make_probe_stmts(idx, expr))
                        fired.add(idx)
            stmt.body, f1 = _inject_var_probes_in_block(stmt.body, var_probes)
            stmt.body = head_probes + stmt.body
            stmt.orelse, f2 = _inject_var_probes_in_block(stmt.orelse, var_probes)
            fired |= f1 | f2
            out.append(stmt)
            continue
        if isinstance(stmt, ast.While):
            stmt.body, f1 = _inject_var_probes_in_block(stmt.body, var_probes)
            stmt.orelse, f2 = _inject_var_probes_in_block(stmt.orelse, var_probes)
            fired |= f1 | f2
            out.append(stmt)
            continue
        if isinstance(stmt, (ast.With, ast.AsyncWith)):
            head_probes = []
            for item in stmt.items:
                if item.optional_vars is not None:
                    for vloc, idxs in var_probes.items():
                        if _target_matches_var(item.optional_vars, vloc) and (
                            expr := _loc_to_expr(vloc)
                        ) is not None:
                            for idx in idxs:
                                head_probes.extend(_make_probe_stmts(idx, expr))
                                fired.add(idx)
            stmt.body, f1 = _inject_var_probes_in_block(stmt.body, var_probes)
            stmt.body = head_probes + stmt.body
            fired |= f1
            out.append(stmt)
            continue
        if isinstance(stmt, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            stmt.body, f1 = _inject_var_probes_in_block(stmt.body, var_probes)
            stmt.orelse, f2 = _inject_var_probes_in_block(stmt.orelse, var_probes)
            stmt.finalbody, f3 = _inject_var_probes_in_block(stmt.finalbody, var_probes)
            fired |= f1 | f2 | f3
            for h in stmt.handlers:
                h.body, fh = _inject_var_probes_in_block(h.body, var_probes)
                fired |= fh
            out.append(stmt)
            continue
        if isinstance(stmt, ast.Match):
            for case in stmt.cases:
                case.body, fc = _inject_var_probes_in_block(case.body, var_probes)
                fired |= fc
            out.append(stmt)
            continue

        out.append(stmt)
        for vloc, idxs in var_probes.items():
            if _stmt_assigns_var(stmt, vloc) and (expr := _loc_to_expr(vloc)) is not None:
                for idx in idxs:
                    out.extend(_make_probe_stmts(idx, expr))
                    fired.add(idx)
    return out, fired


def _rewrite_returns_in_block(stmts: list[ast.stmt], ret_idx: int) -> tuple[list[ast.stmt], bool]:
    out: list[ast.stmt] = []
    saw_return = False
    tag = f"___rt_{ret_idx}"
    for stmt in stmts:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append(stmt)
            continue
        if isinstance(stmt, ast.Return):
            saw_return = True
            if stmt.value is None:
                out.extend(_make_probe_stmts(ret_idx, ast.Constant(value=None)))
                out.append(ast.Return(value=None))
            else:
                out.extend(_make_probe_stmts(ret_idx, stmt.value))
                out.append(ast.Return(value=ast.Name(id=tag, ctx=ast.Load())))
            continue
        if isinstance(stmt, ast.If):
            stmt.body, s1 = _rewrite_returns_in_block(stmt.body, ret_idx)
            stmt.orelse, s2 = _rewrite_returns_in_block(stmt.orelse, ret_idx)
            saw_return = saw_return or s1 or s2
        elif isinstance(stmt, (ast.For, ast.AsyncFor, ast.While)):
            stmt.body, s1 = _rewrite_returns_in_block(stmt.body, ret_idx)
            stmt.orelse, s2 = _rewrite_returns_in_block(stmt.orelse, ret_idx)
            saw_return = saw_return or s1 or s2
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            stmt.body, s1 = _rewrite_returns_in_block(stmt.body, ret_idx)
            saw_return = saw_return or s1
        elif isinstance(stmt, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            stmt.body, s1 = _rewrite_returns_in_block(stmt.body, ret_idx)
            stmt.orelse, s2 = _rewrite_returns_in_block(stmt.orelse, ret_idx)
            stmt.finalbody, s3 = _rewrite_returns_in_block(stmt.finalbody, ret_idx)
            saw_return = saw_return or s1 or s2 or s3
            for h in stmt.handlers:
                h.body, sh = _rewrite_returns_in_block(h.body, ret_idx)
                saw_return = saw_return or sh
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                case.body, sc = _rewrite_returns_in_block(case.body, ret_idx)
                saw_return = saw_return or sc
        out.append(stmt)
    return out, saw_return


def _build_generator_self_call_probe(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, ret_idx: int, in_class: bool
) -> ast.If:
    pos_args: list[ast.expr] = []
    all_pos = [*fn.args.posonlyargs, *fn.args.args]
    is_method = False
    if in_class and all_pos and all_pos[0].arg in ("self", "cls"):
        has_static = any(
            (isinstance(d, ast.Name) and d.id == "staticmethod")
            or (isinstance(d, ast.Attribute) and d.attr == "staticmethod")
            for d in fn.decorator_list
        )
        if not has_static:
            is_method = True

    start_i = 1 if is_method else 0
    for a in all_pos[start_i:]:
        pos_args.append(ast.Name(id=a.arg, ctx=ast.Load()))
    if fn.args.vararg is not None:
        pos_args.append(
            ast.Starred(value=ast.Name(id=fn.args.vararg.arg, ctx=ast.Load()), ctx=ast.Load())
        )
    kw_args: list[ast.keyword] = [
        ast.keyword(arg=ka.arg, value=ast.Name(id=ka.arg, ctx=ast.Load()))
        for ka in fn.args.kwonlyargs
    ]
    if fn.args.kwarg is not None:
        kw_args.append(
            ast.keyword(arg=None, value=ast.Name(id=fn.args.kwarg.arg, ctx=ast.Load()))
        )

    callee_expr: ast.expr = (
        ast.Attribute(
            value=ast.Name(id=all_pos[0].arg, ctx=ast.Load()),
            attr=fn.name,
            ctx=ast.Load(),
        )
        if is_method
        else ast.Name(id=fn.name, ctx=ast.Load())
    )
    call_expr = ast.Call(func=callee_expr, args=pos_args, keywords=kw_args)
    return ast.If(
        test=ast.Call(func=ast.Name(id="bool", ctx=ast.Load()), args=[], keywords=[]),
        body=_make_probe_stmts(ret_idx, call_expr),
        orelse=[],
    )


def _docstring_prefix_len(body: Sequence[ast.stmt]) -> int:
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return 1
    return 0


def _nested_scope_name(parent: str, parent_is_fn: bool, name: str) -> str:
    if parent == "<module>":
        return name
    return f"{parent}.<locals>.{name}" if parent_is_fn else f"{parent}.{name}"


def _instrument_ast_for_sites(
    tree: ast.Module,
    scope_sites: Mapping[str, Mapping[str, int]],
) -> tuple[ast.Module, set[int], dict[int, str]]:
    """Instrument one stripped AST module for all requested (lexical_scope -> var_location -> idx)."""
    new_tree = copy.deepcopy(tree)
    fired_idxs: set[int] = set()
    site_cls_owner: dict[int, str] = {}

    if "<module>" in scope_sites:
        mod_vars = {
            vloc: [idx]
            for vloc, idx in scope_sites["<module>"].items()
            if vloc != "<return>"
        }
        if mod_vars:
            new_tree.body, f_mod = _inject_var_probes_in_block(new_tree.body, mod_vars)
            fired_idxs.update(f_mod)

    def _walk_scope(
        stmts: list[ast.stmt], cur_scope: str, cur_is_fn: bool, cur_cls: str
    ) -> None:
        for stmt in stmts:
            if isinstance(stmt, ast.ClassDef):
                c_scope = _nested_scope_name(cur_scope, cur_is_fn, stmt.name)
                n_cls = f"{cur_cls}.{stmt.name}" if (cur_cls and not cur_is_fn) else stmt.name
                cls_attr_sites = scope_sites.get(c_scope, {})
                for idx in cls_attr_sites.values():
                    site_cls_owner[idx] = n_cls
                if cls_attr_sites:
                    cls_vars = {
                        vloc: [idx] for vloc, idx in cls_attr_sites.items() if "." not in vloc
                    }
                    if cls_vars:
                        stmt.body, fc = _inject_var_probes_in_block(stmt.body, cls_vars)
                        fired_idxs.update(fc)
                _walk_scope(stmt.body, c_scope, False, n_cls)
            elif isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                f_scope = _nested_scope_name(cur_scope, cur_is_fn, stmt.name)
                fn_sites = dict(scope_sites.get(f_scope, {}))
                for idx in fn_sites.values():
                    if cur_cls:
                        site_cls_owner[idx] = cur_cls

                # Collect parent class attribute sites to also probe self.<attr> / cls.<attr>
                inherited_cls_probes: dict[str, list[int]] = defaultdict(list)
                if not cur_is_fn and cur_scope != "<module>" and cur_scope in scope_sites:
                    for attr_name, c_idx in scope_sites[cur_scope].items():
                        if "." not in attr_name and attr_name != "<return>":
                            inherited_cls_probes[f"self.{attr_name}"].append(c_idx)
                            inherited_cls_probes[f"cls.{attr_name}"].append(c_idx)

                param_names = {
                    a.arg
                    for a in (
                        *stmt.args.posonlyargs,
                        *stmt.args.args,
                        *([stmt.args.vararg] if stmt.args.vararg else []),
                        *stmt.args.kwonlyargs,
                        *([stmt.args.kwarg] if stmt.args.kwarg else []),
                    )
                }

                # 1. Variable / attribute assignment probes inside function body
                var_map: dict[str, list[int]] = defaultdict(list)
                for vloc, idx in fn_sites.items():
                    if vloc != "<return>" and vloc not in param_names:
                        var_map[vloc].append(idx)
                for vloc, idxs in inherited_cls_probes.items():
                    var_map[vloc].extend(idxs)

                if var_map:
                    stmt.body, fv = _inject_var_probes_in_block(stmt.body, var_map)
                    fired_idxs.update(fv)

                # 2. Return value probes
                if "<return>" in fn_sites:
                    ret_idx = fn_sites["<return>"]
                    if _has_own_yield(stmt):
                        stmt.body.append(
                            _build_generator_self_call_probe(stmt, ret_idx, bool(cur_cls and not cur_is_fn))
                        )
                        fired_idxs.add(ret_idx)
                    else:
                        orig_terminates = _definitely_terminates(stmt.body)
                        stmt.body, saw_ret = _rewrite_returns_in_block(stmt.body, ret_idx)
                        if not orig_terminates:
                            stmt.body.extend(_make_probe_stmts(ret_idx, ast.Constant(value=None)))
                            fired_idxs.add(ret_idx)
                        elif saw_ret:
                            fired_idxs.add(ret_idx)

                # 3. Parameter probes right after leading docstring
                param_probes: list[ast.stmt] = []
                for p_arg in (
                    *stmt.args.posonlyargs,
                    *stmt.args.args,
                    *([stmt.args.vararg] if stmt.args.vararg else []),
                    *stmt.args.kwonlyargs,
                    *([stmt.args.kwarg] if stmt.args.kwarg else []),
                ):
                    if p_arg.arg in fn_sites:
                        p_idx = fn_sites[p_arg.arg]
                        param_probes.extend(
                            _make_probe_stmts(p_idx, ast.Name(id=p_arg.arg, ctx=ast.Load()))
                        )
                        fired_idxs.add(p_idx)
                if param_probes:
                    doc_len = _docstring_prefix_len(stmt.body)
                    stmt.body = stmt.body[:doc_len] + param_probes + stmt.body[doc_len:]

                _walk_scope(stmt.body, f_scope, True, cur_cls)
            else:
                for child in ast.iter_child_nodes(stmt):
                    if isinstance(child, list):
                        pass
                child_blocks: list[list[ast.stmt]] = []
                for attr_name in ("body", "orelse", "finalbody"):
                    sub = getattr(stmt, attr_name, None)
                    if isinstance(sub, list) and all(isinstance(x, ast.stmt) for x in sub):
                        child_blocks.append(sub)
                if isinstance(stmt, (ast.Try, getattr(ast, "TryStar", ast.Try))):
                    for h in stmt.handlers:
                        child_blocks.append(h.body)
                if isinstance(stmt, ast.Match):
                    for c in stmt.cases:
                        child_blocks.append(c.body)
                for blk in child_blocks:
                    _walk_scope(blk, cur_scope, cur_is_fn, cur_cls)

    _walk_scope(new_tree.body, "<module>", False, "")
    ast.fix_missing_locations(new_tree)
    return new_tree, fired_idxs, site_cls_owner


def instrument_masked_tree_for_reveal_type(
    masked_root: Path,
    target_sites: Sequence[SiteCoord],
    sym_map: ProjectSymbolMap,
) -> InstrumentedProjectPlan:
    """Verify zero leakage and inject syntax-verified `reveal_type(___rt_<idx>)` probes."""
    zero_leak = verify_zero_annotation_leakage(masked_root)
    if not zero_leak:
        raise ValueError(f"Annotation leakage detected in masked project tree: {masked_root}")

    ordered_sites = tuple(target_sites)
    by_mod: dict[str, dict[str, dict[str, int]]] = defaultdict(lambda: defaultdict(dict))
    for idx, (mod, scope, vloc) in enumerate(ordered_sites):
        by_mod[mod][scope][vloc] = idx

    mod_to_masked_file: dict[str, Path] = {}
    for fp in discover_project_py_files(str(masked_root)):
        p = Path(fp).resolve()
        mod = module_qualname_from_path(str(masked_root), str(p))
        mod_to_masked_file[mod] = p

    instrumented_files: list[str] = []
    all_fired: set[int] = set()
    all_cls_owners: dict[int, str] = {}

    for mod, scope_sites in sorted(by_mod.items()):
        file_path = mod_to_masked_file.get(mod)
        if file_path is None or not file_path.is_file():
            continue
        orig_src = file_path.read_text(encoding="utf-8")
        try:
            orig_tree = ast.parse(orig_src, filename=str(file_path))
        except SyntaxError:
            continue

        inst_tree, fired, cls_owners = _instrument_ast_for_sites(orig_tree, scope_sites)
        try:
            unparsed = ast.unparse(inst_tree) + "\n"
            compile(unparsed, str(file_path), "exec")
            file_path.write_text(unparsed, encoding="utf-8")
            instrumented_files.append(str(file_path))
            all_fired |= fired
            all_cls_owners.update(cls_owners)
        except SyntaxError:
            # Per-site safe fallback so a single exotic syntax construct never drops the whole file
            cur_tree = orig_tree
            cur_src = orig_src
            file_fired = False
            for sc, vmap in scope_sites.items():
                for vl, s_idx in vmap.items():
                    cand_tree, f_one, c_one = _instrument_ast_for_sites(cur_tree, {sc: {vl: s_idx}})
                    try:
                        cand_src = ast.unparse(cand_tree) + "\n"
                        compile(cand_src, str(file_path), "exec")
                        cur_tree = ast.parse(cand_src, filename=str(file_path))
                        cur_src = cand_src
                        all_fired |= f_one
                        all_cls_owners.update(c_one)
                        file_fired = True
                    except SyntaxError:
                        continue
            if file_fired:
                file_path.write_text(cur_src, encoding="utf-8")
                instrumented_files.append(str(file_path))

    return InstrumentedProjectPlan(
        sites=ordered_sites,
        site_enclosing_class=all_cls_owners,
        instrumented_files=tuple(sorted(instrumented_files)),
        instrumented_site_count=len(all_fired),
        zero_leakage_verified=zero_leak,
    )


def _split_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    in_quote: str | None = None
    start = 0
    i = 0
    n = len(text)
    sep_len = len(sep)
    while i < n:
        ch = text[i]
        if in_quote is not None:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            in_quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif depth == 0 and text.startswith(sep, i):
            parts.append(text[start:i].strip())
            i += sep_len
            start = i
            continue
        i += 1
    parts.append(text[start:].strip())
    return [p for p in parts if p]


def _normalize_literal_arg(arg_text: str) -> str | None:
    s = arg_text.strip()
    if s in ("None", "NoneType"):
        return "NoneType"
    if s in ("True", "False"):
        return "builtins.bool"
    if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
        return "builtins.str"
    if (s.startswith("b'") and s.endswith("'")) or (s.startswith('b"') and s.endswith('"')):
        return "builtins.bytes"
    try:
        val = ast.literal_eval(s)
    except (ValueError, SyntaxError):
        return None
    if val is None:
        return "NoneType"
    if isinstance(val, bool):
        return "builtins.bool"
    if isinstance(val, int):
        return "builtins.int"
    if isinstance(val, float):
        return "builtins.float"
    if isinstance(val, str):
        return "builtins.str"
    if isinstance(val, bytes):
        return "builtins.bytes"
    return None


def _resolve_atom_type_name(
    head: str,
    site_module: str,
    enclosing_class: str,
    sym_map: ProjectSymbolMap | None,
) -> str | None:
    h = head.strip().strip("'\"")
    if not h or h in _TRIVIAL_TYPE_NAMES:
        return None
    if h in ("None", "NoneType", "builtins.NoneType"):
        return "NoneType"

    # Handle Pyright `Self@ClassName` vs `<TypeVar>@Scope`
    if "@" in h:
        lhs, _, rhs = h.partition("@")
        if lhs == "Self":
            target_cls = rhs.strip() or enclosing_class
            if target_cls:
                return _resolve_atom_type_name(target_cls, site_module, enclosing_class, sym_map)
            return f"{site_module}.{enclosing_class}" if enclosing_class else None
        return None

    if h in ("Self", "typing.Self", "typing_extensions.Self"):
        return f"{site_module}.{enclosing_class}" if enclosing_class else None

    # Ignore bare single-uppercase TypeVars or `~T` (Pytype TypeVar spelling)
    if h.startswith("~") or h.endswith(("_co", "_contra")):
        return None
    stripped_us = h[1:] if h.startswith("_") else h
    if "." not in h and ((len(stripped_us) == 1 and stripped_us.isupper()) or stripped_us in ("KT", "VT")):
        if sym_map is None or h not in sym_map.module_local_classes.get(site_module, {}):
            return None

    if h in ("function", "builtins.function", "method", "builtins.method", "builtin_function_or_method"):
        return "typing.Callable"
    if h == "module" or h == "types.ModuleType":
        return "builtins.module"

    mod_prefix, dot, tail = h.rpartition(".")
    if (not dot or mod_prefix in _TYPING_PREFIXES) and tail in _CONTAINER_CANON:
        return _CONTAINER_CANON[tail]
    if mod_prefix in _TYPING_PREFIXES and tail in ("Any", "NoReturn", "Never", "object", "TypeVar", "ParamSpec"):
        return None
    if mod_prefix in ("typing", "typing_extensions") and tail in ("IO", "TextIO", "BinaryIO", "Pattern", "Match"):
        return f"typing.{tail}"

    if sym_map is not None:
        local_cls = sym_map.module_local_classes.get(site_module, {})
        if h in local_cls:
            return local_cls[h]
        imports = sym_map.module_imports.get(site_module, {})
        first_seg, has_dot, rest_seg = h.partition(".")
        if first_seg in imports:
            expanded = f"{imports[first_seg]}.{rest_seg}" if has_dot else imports[first_seg]
            norm_imp, in_p = normalize_project_qualname(expanded, sym_map)
            if in_p:
                return norm_imp
            return canonical_runtime_type_name(expanded)
        norm_q, in_proj = normalize_project_qualname(h, sym_map)
        if in_proj and (norm_q in sym_map.classes or "." in h):
            return norm_q
        if not dot and h in sym_map.unique_class_by_short_name and not hasattr(builtins, h):
            return sym_map.unique_class_by_short_name[h]

    if not dot and isinstance(getattr(builtins, h, None), type):
        return None if h == "object" else f"builtins.{h}"

    canon = canonical_runtime_type_name(h)
    return None if canon in _TRIVIAL_TYPE_NAMES else canon


def normalize_revealed_type_string(
    raw_type: str,
    *,
    site_module: str = "",
    enclosing_class: str = "",
    sym_map: ProjectSymbolMap | None = None,
    _depth: int = 0,
) -> tuple[str, ...]:
    """Normalize a Pytype / Pyright / Pyre `reveal_type` string under the unified PoTo+ rules."""
    if _depth > 12:
        return ()
    text = raw_type.strip()
    if not text or text in _TRIVIAL_TYPE_NAMES:
        return ()

    # Strip outer quotes if tool wrapped type in backticks or quotes
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("`", '"'):
        text = text[1:-1].strip()

    # Pyright / Pyre callable signatures: `(x: int) -> str`, `Overload[...]`, `BoundMethod[...]`, `typing.Callable(...)...`
    if (
        (text.startswith("(") and ") -> " in text)
        or text.startswith(("Overload[", "BoundMethod[", "typing.Callable(", "Callable("))
    ):
        return ("typing.Callable",)

    # Pytype `<instance of X>` or `<subclass of X>`
    if text.startswith("<subclass of ") and text.endswith(">"):
        return ("builtins.type",)
    if text.startswith("<instance of ") and text.endswith(">"):
        inner_cls = text[len("<instance of ") : -1].strip()
        return normalize_revealed_type_string(
            inner_cls,
            site_module=site_module,
            enclosing_class=enclosing_class,
            sym_map=sym_map,
            _depth=_depth + 1,
        )

    # Top-level `A | B` union
    pipe_parts = _split_top_level(text, "|")
    if len(pipe_parts) > 1:
        merged: set[str] = set()
        for part in pipe_parts:
            merged.update(
                normalize_revealed_type_string(
                    part,
                    site_module=site_module,
                    enclosing_class=enclosing_class,
                    sym_map=sym_map,
                    _depth=_depth + 1,
                )
            )
        return tuple(sorted(merged))

    # Subscripted generics: `Union[...]`, `Optional[...]`, `Literal[...]`, `List[...]`, `type[...]`, etc.
    lbrack = text.find("[")
    if lbrack > 0 and text.endswith("]"):
        head = text[:lbrack].strip()
        inner = text[lbrack + 1 : -1].strip()
        tail = head.rsplit(".", 1)[-1]
        args = _split_top_level(inner, ",")

        if tail == "Union":
            merged = set()
            for a in args:
                merged.update(
                    normalize_revealed_type_string(
                        a,
                        site_module=site_module,
                        enclosing_class=enclosing_class,
                        sym_map=sym_map,
                        _depth=_depth + 1,
                    )
                )
            return tuple(sorted(merged))

        if tail == "Optional":
            merged = {"NoneType"}
            if args:
                merged.update(
                    normalize_revealed_type_string(
                        args[0],
                        site_module=site_module,
                        enclosing_class=enclosing_class,
                        sym_map=sym_map,
                        _depth=_depth + 1,
                    )
                )
            # If Optional[Any] / Optional[Unknown], keep only if inner resolved to a concrete type
            return tuple(sorted(merged)) if len(merged) > 1 else ()

        if tail == "Literal":
            lit_types = {
                lt for a in args if (lt := _normalize_literal_arg(a)) is not None
            }
            return tuple(sorted(lit_types))

        if tail == "LiteralString":
            return ("builtins.str",)

        if tail in _UNWRAP_WRAPPERS and args:
            return normalize_revealed_type_string(
                args[0],
                site_module=site_module,
                enclosing_class=enclosing_class,
                sym_map=sym_map,
                _depth=_depth + 1,
            )

        resolved_head = _resolve_atom_type_name(head, site_module, enclosing_class, sym_map)
        return (resolved_head,) if resolved_head else ()

    if text.endswith("LiteralString"):
        return ("builtins.str",)

    resolved = _resolve_atom_type_name(text, site_module, enclosing_class, sym_map)
    return (resolved,) if resolved else ()


def _build_records_from_raw_site_types(
    raw_by_idx: Mapping[int, Iterable[str]],
    plan: InstrumentedProjectPlan,
    sym_map: ProjectSymbolMap,
) -> tuple[list[NormalizedTypeRecord], list[dict[str, object]]]:
    records: list[NormalizedTypeRecord] = []
    serialized: list[dict[str, object]] = []
    for idx, (mod, scope, vloc) in enumerate(plan.sites):
        encl_cls = plan.site_enclosing_class.get(idx, "")
        norm_set: set[str] = set()
        raw_list = list(raw_by_idx.get(idx, ()))
        for raw_t in raw_list:
            norm_set.update(
                normalize_revealed_type_string(
                    raw_t,
                    site_module=mod,
                    enclosing_class=encl_cls,
                    sym_map=sym_map,
                )
            )
        ordered = tuple(sorted(norm_set))
        rec = NormalizedTypeRecord(mod, scope, vloc, ordered, not bool(ordered))
        records.append(rec)
        serialized.append(
            {
                "module": mod,
                "lexical_scope": scope,
                "var_location": vloc,
                "inferred_types": list(ordered),
                "raw_revealed": raw_list,
            }
        )
    return records, serialized


def _parse_pytype_diagnostics(
    combined_output: str, scratch_root: Path
) -> dict[int, list[str]]:
    file_line_cache: dict[Path, list[str]] = {}
    raw_by_idx: dict[int, list[str]] = defaultdict(list)

    for line in combined_output.splitlines():
        m = _PYTYPE_DIAG_RE.match(line.strip())
        if not m:
            continue
        raw_file = m.group("file")
        lineno = int(m.group("line"))
        typ_str = m.group("typ").strip()
        fpath = Path(raw_file)
        if not fpath.is_absolute():
            fpath = (scratch_root / fpath).resolve()
        if fpath not in file_line_cache:
            try:
                file_line_cache[fpath] = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                file_line_cache[fpath] = []
        src_lines = file_line_cache[fpath]
        if 1 <= lineno <= len(src_lines):
            window = "\n".join(src_lines[max(0, lineno - 2) : min(len(src_lines), lineno + 1)])
            tag_m = _RT_TAG_RE.search(window)
            if tag_m:
                raw_by_idx[int(tag_m.group("idx"))].append(typ_str)
    return raw_by_idx


def _parse_pyright_json(stdout: str) -> dict[int, list[str]]:
    raw_by_idx: dict[int, list[str]] = defaultdict(list)
    start = stdout.find("{")
    if start < 0:
        return raw_by_idx
    try:
        data = json.loads(stdout[start:])
    except ValueError:
        return raw_by_idx
    diags = data.get("generalDiagnostics")
    if not isinstance(diags, list):
        return raw_by_idx
    for diag in diags:
        if not isinstance(diag, dict):
            continue
        msg = diag.get("message")
        if not isinstance(msg, str):
            continue
        m = _PYRIGHT_MSG_RE.search(msg)
        if not m:
            continue
        tag_m = _RT_TAG_RE.fullmatch(m.group("var").strip())
        if tag_m:
            raw_by_idx[int(tag_m.group("idx"))].append(m.group("typ").strip())
    return raw_by_idx


def _parse_pyre_stdout(combined_output: str) -> dict[int, list[str]]:
    raw_by_idx: dict[int, list[str]] = defaultdict(list)
    for line in combined_output.splitlines():
        m = _PYRE_DIAG_RE.search(line)
        if not m:
            continue
        tag_m = _RT_TAG_RE.fullmatch(m.group("var").strip())
        if tag_m:
            raw_by_idx[int(tag_m.group("idx"))].append(m.group("typ").strip())
    return raw_by_idx


def _prepare_masked_benchmark(
    project_root: Path,
    extra_sites: Sequence[SiteCoord] = (),
) -> tuple[ProjectSymbolMap, MaskedAnnotationBenchmark, tuple[SiteCoord, ...]]:
    sym_map = build_project_symbol_map(project_root)
    loaded: list[LoadedSourceFile] = []
    for fp in sym_map.discovered_files:
        mod = sym_map.file_to_module[str(Path(fp).resolve())]
        try:
            loaded.append(load_python_ast(fp, mod))
        except FrontendSyntaxIsolationError:
            continue
    benchmark = extract_and_mask_pep484_annotations(loaded)
    merged_sites = sorted(set(benchmark.ground_truth.keys()) | set(extra_sites))
    return sym_map, benchmark, tuple(merged_sites)


def _run_pytype_on_scratch(
    scratch_dir: Path,
    plan: InstrumentedProjectPlan,
    timeout_sec: float,
    max_rss_mb: float,
) -> tuple[CommandResult, dict[int, list[str]]]:
    pypath_parts = [str(scratch_dir)]
    if (scratch_dir / "src").is_dir() and not (scratch_dir / "src" / "__init__.py").exists():
        pypath_parts.append(str(scratch_dir / "src"))
    pypath = os.pathsep.join(pypath_parts)

    # Patch PytypeRunner so `reveal-type` diagnostics exit 0 in Ninja while emitting .pyi stubs
    # across the entire dependency DAG in one pass.
    wrapper = (
        "import sys\n"
        "from pytype.tools.analyze_project import main, pytype_runner\n"
        "_orig = pytype_runner.PytypeRunner.get_pytype_command_for_ninja\n"
        "def _patched(self, report_errors):\n"
        "    cmd = _orig(self, report_errors)\n"
        "    return cmd[:-1] + ['--return-success', cmd[-1]] if report_errors else cmd\n"
        "pytype_runner.PytypeRunner.get_pytype_command_for_ninja = _patched\n"
        "sys.exit(main.main())\n"
    )
    cmd = [
        sys.executable,
        "-c",
        wrapper,
        "--keep-going",
        "--disable",
        "import-error",
        "-P",
        pypath,
        "-V",
        "3.11",
        "-j",
        "1",
        *plan.instrumented_files,
    ]
    res = run_monitored_command(
        cmd,
        cwd=scratch_dir,
        env={"PYTHONPATH": pypath},
        timeout_sec=timeout_sec,
        max_rss_mb=max_rss_mb,
        set_rlimit_as=True,
    )
    parsed = _parse_pytype_diagnostics(res.stdout + "\n" + res.stderr, scratch_dir) if res.status == "OK" else {}
    return res, parsed


def _run_pyright_on_scratch(
    scratch_dir: Path,
    plan: InstrumentedProjectPlan,
    receipt_path: str,
    timeout_sec: float,
    max_rss_mb: float,
) -> tuple[CommandResult, dict[int, list[str]]]:
    extra_paths = ["."]
    if (scratch_dir / "src").is_dir() and not (scratch_dir / "src" / "__init__.py").exists():
        extra_paths.append("src")
    rel_files = [Path(fp).resolve().relative_to(scratch_dir).as_posix() for fp in plan.instrumented_files]
    cfg = {
        "include": rel_files or ["."],
        "extraPaths": extra_paths,
        "pythonVersion": "3.11",
        "typeCheckingMode": "basic",
    }
    (scratch_dir / "pyrightconfig.json").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    cmd = [receipt_path, "--outputjson", str(scratch_dir)]
    res = run_monitored_command(
        cmd,
        cwd=scratch_dir,
        timeout_sec=timeout_sec,
        max_rss_mb=max_rss_mb,
        set_rlimit_as=False,
    )
    parsed = _parse_pyright_json(res.stdout) if res.status == "OK" else {}
    return res, parsed


def _run_pyre_on_scratch(
    scratch_dir: Path,
    receipt_path: str,
    timeout_sec: float,
    max_rss_mb: float,
) -> tuple[CommandResult, dict[int, list[str]]]:
    cfg: dict[str, object] = {
        "source_directories": ["."],
        "typeshed": PYRE_TYPESHED_DEFAULT,
    }
    if (scratch_dir / "src").is_dir() and not (scratch_dir / "src" / "__init__.py").exists():
        cfg["search_path"] = ["src"]
    (scratch_dir / ".pyre_configuration").write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    cmd = [receipt_path, "--noninteractive", "check"]
    res = run_monitored_command(
        cmd,
        cwd=scratch_dir,
        timeout_sec=timeout_sec,
        max_rss_mb=max_rss_mb,
        set_rlimit_as=False,
    )
    parsed = _parse_pyre_stdout(res.stdout + "\n" + res.stderr) if res.status == "OK" else {}
    return res, parsed


def run_reveal_type_baselines_for_project(
    project_root: str | Path,
    out_dir: str | Path,
    *,
    tools: Iterable[str] = ("pytype", "pyright", "pyre"),
    project_name: str | None = None,
    extra_sites: Sequence[SiteCoord] = (),
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    max_rss_mb: float = DEFAULT_MAX_RSS_MB,
) -> dict[str, Path]:
    """Build one zero-leakage stripped & instrumented project tree and run requested type checkers."""
    root = Path(project_root).resolve()
    dst_dir = Path(out_dir).resolve()
    dst_dir.mkdir(parents=True, exist_ok=True)
    proj_label = project_name or root.name
    requested_tools = tuple(tools)
    for t in requested_tools:
        if t not in ("pytype", "pyright", "pyre"):
            raise ValueError(f"Unsupported type baseline '{t}'")

    sym_map, benchmark, target_sites = _prepare_masked_benchmark(root, extra_sites=extra_sites)
    outputs: dict[str, Path] = {}

    with tempfile.TemporaryDirectory(prefix="s9_reveal_") as td:
        td_path = Path(td)
        base_masked = td_path / "masked_base"
        write_masked_project_tree(root, benchmark.masked_files, base_masked)
        plan = instrument_masked_tree_for_reveal_type(base_masked, target_sites, sym_map)

        for tool in requested_tools:
            receipt = collect_tool_receipt(tool)
            out_json = dst_dir / f"{proj_label}_{tool}.json"

            if not sym_map.discovered_files:
                empty_res = CommandResult("INCOMPATIBLE", 1, 0.0, 0.0, 0.0, "", "No Python files")
                outputs[tool] = write_normalized_baseline_json(
                    out_json,
                    project_name=proj_label,
                    tool_receipt=receipt,
                    cmd_result=empty_res,
                    loc=0,
                )
                continue

            if not plan.instrumented_files or not plan.sites:
                ok_empty = CommandResult("OK", 0, 0.0, 0.0, 0.0, "", "")
                outputs[tool] = write_normalized_baseline_json(
                    out_json,
                    project_name=proj_label,
                    tool_receipt=receipt,
                    cmd_result=ok_empty,
                    loc=sym_map.loc,
                    extra_metadata={
                        "total_target_sites": len(plan.sites),
                        "instrumented_site_count": 0,
                        "covered_site_count": 0,
                        "zero_annotation_leakage_verified": plan.zero_leakage_verified,
                    },
                )
                continue

            tool_scratch = td_path / f"run_{tool}"
            shutil.copytree(base_masked, tool_scratch)
            rel_inst = [
                str((tool_scratch / Path(fp).relative_to(base_masked)).resolve())
                for fp in plan.instrumented_files
            ]
            tool_plan = InstrumentedProjectPlan(
                sites=plan.sites,
                site_enclosing_class=plan.site_enclosing_class,
                instrumented_files=tuple(rel_inst),
                instrumented_site_count=plan.instrumented_site_count,
                zero_leakage_verified=plan.zero_leakage_verified,
            )

            if tool == "pytype":
                res, raw_by_idx = _run_pytype_on_scratch(
                    tool_scratch, tool_plan, timeout_sec, max_rss_mb
                )
            elif tool == "pyright":
                res, raw_by_idx = _run_pyright_on_scratch(
                    tool_scratch, tool_plan, receipt.path, timeout_sec, max_rss_mb
                )
            else:
                res, raw_by_idx = _run_pyre_on_scratch(
                    tool_scratch, receipt.path, timeout_sec, max_rss_mb
                )

            records, serialized_types = (
                _build_records_from_raw_site_types(raw_by_idx, tool_plan, sym_map)
                if res.status == "OK"
                else ([], [])
            )
            covered_count = sum(1 for r in records if r.inferred_types)
            eval_summary = (
                evaluate_masked_type_predictions(records, benchmark)
                if (res.status == "OK" and benchmark.total_annotations > 0)
                else {}
            )
            extra: dict[str, object] = {
                "total_target_sites": len(tool_plan.sites),
                "instrumented_site_count": tool_plan.instrumented_site_count,
                "covered_site_count": covered_count,
                "zero_annotation_leakage_verified": tool_plan.zero_leakage_verified,
                "masked_eval_summary": eval_summary,
            }
            if res.status != "OK":
                extra["error_message"] = (res.stderr or res.stdout)[-1000:]

            outputs[tool] = write_normalized_baseline_json(
                out_json,
                project_name=proj_label,
                tool_receipt=receipt,
                cmd_result=res,
                loc=sym_map.loc,
                types=serialized_types,
                extra_metadata=extra,
            )

    return outputs


def _load_extra_sites_json(sites_json_path: Path) -> list[SiteCoord]:
    raw = json.loads(sites_json_path.read_text(encoding="utf-8"))
    coords: list[SiteCoord] = []
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, list) and len(item) == 3 and all(isinstance(x, str) for x in item):
                coords.append((item[0], item[1], item[2]))
    elif isinstance(raw, dict):
        # Support PyDySem ground_truth.json `exact_var_types`
        evt = raw.get("types_sidecar") or raw.get("exact_var_types", raw)
        if isinstance(evt, list):
            for row in evt:
                if isinstance(row, dict):
                    m = row.get("module")
                    s = row.get("scope") or row.get("lexical_scope")
                    v = row.get("var") or row.get("var_location")
                    if isinstance(m, str) and isinstance(s, str) and isinstance(v, str):
                        coords.append((m, s, v))
        elif isinstance(evt, dict):
            for key in evt:
                if isinstance(key, str) and key.count(":") == 2:
                    m, s, v = key.split(":")
                    coords.append((m, s, v))
    return coords


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--project-name", default=None)
    parser.add_argument("--tools", nargs="+", default=["pytype", "pyright", "pyre"])
    parser.add_argument("--extra-sites-json", type=Path, default=None)
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC)
    parser.add_argument("--max-rss-mb", type=float, default=DEFAULT_MAX_RSS_MB)
    args = parser.parse_args(argv)

    extra_sites = _load_extra_sites_json(args.extra_sites_json) if args.extra_sites_json else ()
    written = run_reveal_type_baselines_for_project(
        args.project_root,
        args.out_dir,
        tools=args.tools,
        project_name=args.project_name,
        extra_sites=extra_sites,
        timeout_sec=args.timeout,
        max_rss_mb=args.max_rss_mb,
    )
    for tool, path in written.items():
        data = json.loads(path.read_text(encoding="utf-8"))
        print(
            f"[{tool}] status={data['status']} covered={data.get('covered_site_count', 0)}"
            f"/{data.get('total_target_sites', 0)} "
            f"zero_leak={data.get('zero_annotation_leakage_verified')} "
            f"wall={data['wall_time_sec']}s rss={data['peak_rss_mb']}MB -> {path}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
