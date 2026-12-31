"""Static AST redline checks (B1-B6) and frozen SHA-256 guard for PythonStAn."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Final

FROZEN_MANIFEST_REL: Final = "scripts/frozen_manifest.json"
_PROBES: Final = (
    "contextmanager_and_generators dict_identity_keys_and_live_views end_to_end_global_andersen "
    "four_stage_closed_loop frontend_zero_file_drop guarded_dispatch_refinement "
    "library_entry_roots local_ai_full_precision oop_init_mro_super_descriptors "
    "pep570_wraps_partial_closure pkg_reexport_and_delayed_import"
)
FROZEN_READONLY_PATHS: Final[tuple[str, ...]] = tuple(
    f"tests/golden_probes/test_probe_{s}.py" for s in _PROBES.split()
)
LAWS: Final = "tests/soundness/test_algebraic_provenance_laws.py"
_PKGS: Final = (
    r"akshare|celery|cerberus|code2flow|dh[_-]virtualenv|diskcache|elasticsearch[_-]dsl(?:-py)?"
    r"|errbot|flask[_-]api|funcy|furl|geopy|graphene|gunicorn|html2text|lektor|mezzanine|moviepy"
    r"|pdoc|pickledb|pillow|pudb|pydub|pyjwt|pypdf|pyquery|python[_-]decouple|python[_-]future"
    r"|python[_-]patterns|pythonrobotics|pyvips|seaborn|streamparse|structlog|supervisor|thefuck"
    r"|uvicorn|wtforms|zerorpc(?:-python)?"
)
_PRIV: Final = (
    r"EchoingStdin|DjangoCache|FanoutCache|BoundLoggerLazyProxy|MultiCommand|AliasedGroup"
    r"|FormMeta|_caches_setting_base|_result_callback|get_binary_stream"
)
_BENCH_RE: Final = re.compile(
    rf"(?:{_PRIV}|src\.click|click\.(?:core|testing)|Context\.invoke"
    rf"|(?:arrow|schedule|grab|decouple)[:.])|(?<![A-Za-z0-9])(?i:{_PKGS})(?![A-Za-z0-9])"
)
_IDENT_RE: Final = re.compile(rf"^(?:{_PRIV}|(?i:{_PKGS}))$")
_SCALES: Final = frozenset(re.findall(
    r"\S+", "module_trees scope_ids scope_ids_in_project units all_units modules project_files"
)) | {"mod_trees"}
_VAL_CTORS: Final = frozenset(("ProductLatticeVal", "_Val", "_Value"))
_EXACT_CTORS: Final = _VAL_CTORS | frozenset(("from_exact_atom", "from_exact_atoms"))
_SINKS: Final = frozenset(re.findall(
    r"\S+", "add_base_fact install_certified_redirect _queue_or_commit_fact _commit_producer_fact"
))
_PREDS: Final = frozenset(("len", "bool", "int", "any", "all", "contains", "is_empty"))

@dataclass(frozen=True, slots=True)
class LintViolation:
    """A static boundary or style violation at a source location."""
    file_path: str
    line: int
    code: str
    message: str

def _hash_issue(repo_root: Path, rel: str, expected: object) -> LintViolation | None:
    target = repo_root / rel
    if not isinstance(expected, str):
        return LintViolation(rel, 1, "FROZEN001", f"Missing hash entry for '{rel}'")
    if not target.is_file() or target.is_symlink():
        return LintViolation(rel, 1, "FROZEN001", f"Missing frozen file '{rel}'")
    if sha256(target.read_bytes()).hexdigest() != expected:
        return LintViolation(rel, 1, "FROZEN001", f"Frozen SHA-256 mismatch for '{rel}'")
    return None

def check_frozen_file_hashes(repo_root: Path, manifest_path: Path) -> list[LintViolation]:
    """Verify SHA-256 of every path in FROZEN_READONLY_PATHS; emit FROZEN001 on mismatch."""
    if not manifest_path.is_file():
        return []
    in_repo = manifest_path.is_relative_to(repo_root)
    rel = manifest_path.relative_to(repo_root).as_posix() if in_repo else manifest_path.as_posix()
    try:
        raw: object = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    recorded = raw.get("frozen_readonly_sha256") if isinstance(raw, dict) else None
    if not isinstance(recorded, dict):
        return [LintViolation(rel, 1, "FROZEN001", "Invalid frozen_manifest.json")]
    bad = [v for p in FROZEN_READONLY_PATHS if (v := _hash_issue(repo_root, p, recorded.get(p)))]
    if set(recorded) - set(FROZEN_READONLY_PATHS):
        bad.append(LintViolation(rel, 1, "MANIFEST001", "Only golden probes may be frozen"))
    return bad


def check_provenance_suite(repo_root: Path) -> list[LintViolation]:
    """Lint is static. The offline replay and pytest run the same executable laws."""
    manifest = repo_root / FROZEN_MANIFEST_REL
    if not manifest.is_file() or manifest.is_symlink():
        return [LintViolation(FROZEN_MANIFEST_REL, 1, "MANIFEST001", "Missing local manifest")]
    suite = repo_root / LAWS
    if not suite.is_file() or suite.is_symlink():
        return [LintViolation(LAWS, 1, "LAW001", "Missing executable provenance suite")]
    try:
        module = ast.parse(suite.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return [LintViolation(LAWS, 1, "LAW001", "Unreadable provenance suite")]
    names = {node.name for node in module.body if isinstance(node, ast.FunctionDef)}
    required = {
        "test_join_laws", "test_delta_reconstruction", "test_no_heuristic_promotion",
        "test_ports_never_close_by_join", "test_independent_quotients", "run_laws",
    }
    return [LintViolation(LAWS, 1, "LAW001", f"Missing {n}") for n in sorted(required - names)]

def _is_scale_pair(lhs: ast.expr, rhs: ast.expr) -> bool:
    for a, b in ((lhs, rhs), (rhs, lhs)):
        match a, b:
            case ast.Call(func=ast.Name("len"), args=[tgt]), ast.Constant(n) if (
                type(n) is int and n >= 3
            ):
                for sub in ast.walk(tgt):
                    match sub:
                        case ast.Name(id=s) | ast.Attribute(attr=s) if s in _SCALES:
                            return True
    return False
def _b1_hit(node: ast.AST, docs: set[ast.Constant]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node not in docs:
        hit = _BENCH_RE.search(node.value)
        return f"Benchmark literal '{hit.group(0)}' is forbidden" if hit else None
    if isinstance(node, ast.Attribute):
        base_ok = isinstance(node.value, ast.Name) and bool(_IDENT_RE.match(node.value.id))
        if _IDENT_RE.match(node.attr) or base_ok:
            return f"Benchmark attribute '{node.attr}' is forbidden"
    if isinstance(node, ast.Compare):
        pairs = zip((node.left, *node.comparators), node.comparators, strict=False)
        if any(_is_scale_pair(a, b) for a, b in pairs):
            return "Magic module/scope count guard is forbidden"
    return None

def check_benchmark_coupling_ast(
    tree: ast.Module, rel_posix: str, layer: int
) -> list[LintViolation]:
    """Emit B1_BENCHMARK_COUPLING if layers 1..7 contain string literals or attribute checks
    matching the 39 DyPyBench package/private-class banlist or module/scope count magic guards."""
    if not 1 <= layer <= 7:
        return []
    docs: set[ast.Constant] = set()
    scopes = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for n in ast.walk(tree):
        if (
            isinstance(n, scopes) and n.body and isinstance(e := n.body[0], ast.Expr)
            and isinstance(e.value, ast.Constant) and isinstance(e.value.value, str)
        ):
            docs.add(e.value)
    hits = {(getattr(n, "lineno", 1), m) for n in ast.walk(tree) if (m := _b1_hit(n, docs))}
    return [LintViolation(rel_posix, ln, "B1_BENCHMARK_COUPLING", msg) for ln, msg in sorted(hits)]

def _tail(node: ast.AST) -> str:
    match node:
        case ast.Call(func=ast.Name(name)) | ast.Call(func=ast.Attribute(attr=name)):
            return name
    return ""
def _call_is_heur(call: ast.Call, tainted: set[str], all_known: bool) -> bool:
    name = _tail(call)
    if all_known and name == "all_known_atoms":
        return True
    if name in _VAL_CTORS:
        kws = [k.value for k in call.keywords if k.arg == "v_exact"]
        return any(_is_heur(a, tainted, True) for a in (*call.args[:1], *kws))
    kws = [k.value for k in call.keywords if k.arg != "v_heur"]
    return any(_is_heur(a, tainted, all_known) for a in (call.func, *call.args, *kws))
def _is_heur(node: ast.AST | None, tainted: set[str], all_known: bool = False) -> bool:
    if node is None or isinstance(node, ast.Compare) or _tail(node) in _PREDS:
        return False
    if isinstance(node, ast.Attribute):
        return node.attr == "v_heur" or _is_heur(node.value, tainted, all_known)
    if isinstance(node, ast.Name):
        return node.id in tainted
    if isinstance(node, ast.Call):
        return _call_is_heur(node, tainted, all_known)
    kids = (node.body, node.orelse) if isinstance(node, ast.IfExp) else ast.iter_child_nodes(node)
    return any(_is_heur(c, tainted, all_known) for c in kids)
def _has_exact(node: ast.AST) -> bool:
    if isinstance(node, ast.Compare) or _tail(node) in _PREDS:
        return False
    if isinstance(node, ast.Attribute) and node.attr == "v_exact":
        return True
    kids = (node.body, node.orelse) if isinstance(node, ast.IfExp) else ast.iter_child_nodes(node)
    return any(_has_exact(c) for c in kids)
def _mixes(expr: ast.AST, tainted: set[str]) -> bool:
    for s in ast.walk(expr):
        is_m = isinstance(s, (ast.IfExp, ast.BoolOp, ast.BinOp)) or _tail(s) == "union"
        if is_m and _has_exact(s) and _is_heur(s, tainted):
            return True
    return False
def _is_redirect_sink(call: ast.Call) -> bool:
    reds = ("CERTIFIED_ANCHOR_REDIRECT", "CERTIFIED_REDIRECT")
    return _tail(call) in _SINKS or any(
        isinstance(n, ast.Attribute) and n.attr in reds for n in ast.walk(call)
    )
def _call_launders(call: ast.Call, tainted: set[str]) -> bool:
    kws = [k.value for k in call.keywords if k.arg == "v_exact"]
    pos = list(call.args[:1]) if _tail(call) in _EXACT_CTORS else []
    if any(_is_heur(a, tainted, True) for a in (*kws, *pos)):
        return True
    if not _is_redirect_sink(call):
        return False
    ops = (*call.args, *(k.value for k in call.keywords if k.arg != "v_heur"))
    return any(_is_heur(op, tainted) for op in ops)
def _check_lhs(
    lhs: Sequence[ast.expr], val: ast.expr, ln: int, tainted: set[str], found: set[tuple[int, str]]
) -> None:
    is_heur_var = all(isinstance(t, ast.Name) and "heur" in t.id.lower() for t in lhs)
    if not is_heur_var and _mixes(val, tainted):
        found.add((ln, "Fallback or merge of .v_heur with .v_exact is forbidden"))
    is_h = _is_heur(val, tainted)
    is_ha = is_h or _is_heur(val, tainted, True)
    for target in lhs:
        match target:
            case ast.Attribute(attr="v_exact") | ast.Name(id="v_exact") if is_ha:
                found.add((ln, "Assigning .v_heur into v_exact is forbidden"))
        if isinstance(target, ast.Name) and is_h:
            tainted.add(target.id)
def _audit_calls(kids: Sequence[ast.AST], tainted: set[str], found: set[tuple[int, str]]) -> None:
    for child in kids:
        if not isinstance(child, ast.stmt):
            for sub in ast.walk(child):
                if isinstance(sub, ast.Call) and _call_launders(sub, tainted):
                    found.add((sub.lineno, "Passing .v_heur into exact fact is forbidden"))
def _audit_scope_heur(body: Sequence[ast.stmt]) -> set[tuple[int, str]]:
    tainted, found, stack = set[str](), set[tuple[int, str]](), list(reversed(body))
    while stack:
        st = stack.pop()
        if isinstance(st, ast.Assign):
            _check_lhs(st.targets, st.value, st.lineno, tainted, found)
        elif isinstance(st, (ast.AnnAssign, ast.AugAssign)) and st.value is not None:
            _check_lhs((st.target,), st.value, st.lineno, tainted, found)
        elif isinstance(st, ast.Return) and st.value and _mixes(st.value, tainted):
            found.add((st.lineno, "Returning merged .v_heur/.v_exact is forbidden"))
        if not isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kids = list(ast.iter_child_nodes(st))
            stack.extend(reversed([c for c in kids if isinstance(c, ast.stmt)]))
            _audit_calls(kids, tainted, found)
    return found

def check_heur_laundering_ast(tree: ast.Module, rel_posix: str, layer: int) -> list[LintViolation]:
    """Emit B2_HEUR_LAUNDERING if layers 3..6 assign or fallback `.v_heur` into `v_exact`
    or pass `v_heur` into `CERTIFIED_ANCHOR_REDIRECT` / `add_base_fact(v_exact=...)`."""
    if not 3 <= layer <= 6:
        return []
    fns = (n.body for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)))
    found = {hit for body in (tree.body, *fns) for hit in _audit_scope_heur(body)}
    return [LintViolation(rel_posix, ln, "B2_HEUR_LAUNDERING", msg) for ln, msg in sorted(found)]

def _sim_aliases(tree: ast.Module) -> tuple[set[str], set[str], set[str]]:
    mods, fns, clients = {"ast"}, set[str](), {"LLMProviderClient"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name == "ast":
                    mods.add(a.asname or "ast")
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                local = a.asname or a.name
                if a.name == "LLMProviderClient":
                    clients.add(local)
                elif (node.module, a.name) == ("ast", "parse"):
                    fns.add(local)
    return mods, fns, clients
def _uses_ast_parse(root: ast.AST, mods: set[str], fns: set[str], helpers: set[str]) -> bool:
    for node in ast.walk(root):
        match node:
            case ast.Call(func=ast.Name(fn)) if fn in fns or fn in helpers:
                return True
            case ast.Call(func=ast.Attribute(ast.Name(m), "parse")) if m in mods:
                return True
            case ast.Call(func=ast.Attribute(attr=fn)) if fn in helpers:
                return True
    return False
def _is_sim_cls(cls: ast.ClassDef, clients: set[str]) -> bool:
    if "RealisticLLMClient" in cls.name or "Simulator" in cls.name:
        return True
    fns = (ast.FunctionDef, ast.AsyncFunctionDef)
    if any(isinstance(m, fns) and m.name == "complete" for m in cls.body):
        return True
    bases = (b.id if isinstance(b, ast.Name) else getattr(b, "attr", "") for b in cls.bases)
    return any(name in clients for name in bases)

def check_fake_llm_simulator_ast(tree: ast.Module, rel_posix: str) -> list[LintViolation]:
    """Emit B3_FAKE_LLM_SIM if non-test code subclasses LLMProviderClient with local ast.parse."""
    if rel_posix.startswith("tests/") or "/tests/" in rel_posix:
        return []
    mods, fns, clients = _sim_aliases(tree)
    top = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    helpers = {n.name for n in top if _uses_ast_parse(n, mods, fns, set())}
    classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef) and _is_sim_cls(n, clients)]
    hits = [
        LintViolation(rel_posix, c.lineno, "B3_FAKE_LLM_SIM", f"Fake LLM simulator '{c.name}'")
        for c in classes if _uses_ast_parse(c, mods, fns, helpers)
    ]
    return sorted(hits, key=lambda v: v.line)
