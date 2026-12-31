"""Record physical expression positions on a bounded single-invocation proof.

The scope is an ordinary, fresh import and one no-argument application call.
No program is executed. The entire partial trace is discarded on refusal.
"""
from __future__ import annotations

import ast
import sys
from hashlib import sha256
from pathlib import Path

from pythonstan.tcb_core.gates.finite_control_v31 import Raised
from pythonstan.tcb_core.gates.finite_domain_v31 import Function, Unknown, require, scalar
from pythonstan.tcb_core.gates.finite_extended_v31 import Extended, Invocation, _certify
from pythonstan.tcb_core.gates.finite_inputs_v31 import Inputs
from pythonstan.tcb_core.gates.finite_properties_v31 import _Descriptors
from pythonstan.tcb_core.gates.finite_v31 import snapshot
from pythonstan.tcb_core.global_base.invocation_storage_v31 import Definition, Step


def _identity(fn):
    return Definition(fn.module.name, fn.name, fn.syntax.lineno, fn.syntax.col_offset)


def _kind(node):
    if isinstance(node, ast.Call):
        return "call"
    if isinstance(node, ast.Attribute):
        return "store" if isinstance(node.ctx, ast.Store) else "load"
    if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn)):
        return "membership"
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
        return "subscript"
    return None


class _Trace:
    def __init__(self, trees, inputs, fuel):
        super().__init__(trees, inputs, fuel)
        self.instructions = set()
        self.position = None

    def expr(self, node, fr):
        previous = self.position
        self.position = node, fr.fn
        try:
            return super().expr(node, fr)
        finally:
            self.position = previous

    def store(self, dst, value, fr):
        previous = self.position
        self.position = dst, fr.fn
        try:
            return super().store(dst, value, fr)
        finally:
            self.position = previous

    def transfer(self, fn, args, at):
        if at is not None and self.position is not None:
            node, host = self.position
            kind = _kind(node)
            if kind and at == (host.name, node.lineno):
                self.instructions.add(Step(
                    _identity(host), (node.lineno, node.col_offset),
                    (node.end_lineno, node.end_col_offset), kind, _identity(fn),
                ))
        previous = self.position
        self.position = None
        try:
            return super().transfer(fn, args, at)
        finally:
            self.position = previous


class _Ordinary(_Trace, Extended):
    pass


class _Property(_Trace, _Descriptors):
    pass


def _compiled(root, hashes, files):
    paths = {str(root / (name + ".py")): value for name, value in hashes.items()}
    require(paths and files == paths, "flat compilation required")
    require(not set(hashes) & sys.stdlib_module_names, "standard module collision")
    h = sha256()
    for path, value in sorted(paths.items()):
        h.update(Path(path).name.encode() + b"\0" + bytes.fromhex(value))
    return h.hexdigest()


def _guard(trees):
    # The source location for driving an awaitable can differ from the
    # generating expression even when both are on a single Python line.
    for tree in trees.values():
        for node in ast.walk(tree):
            require(not isinstance(node, (ast.AsyncFunctionDef, ast.AsyncWith, ast.Await,
                                           ast.AsyncFor, ast.Yield, ast.YieldFrom)), "deferred control")
            if isinstance(node, ast.comprehension):
                require(not node.is_async, "deferred iterable")
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                require(node.id not in {"object", "__file__", "__builtins__"}, "shadowed primitive")


def _attempt(cls, root, trees, source, module, entry, fuel):
    m = cls(trees, Inputs(root), fuel)
    fn = m.load(module).bindings[entry]
    if not (isinstance(fn, Function) and fn.mode == "direct" and fn.module.name == module):
        raise Unknown("entry")
    result = m.transfer(fn, (), None)
    if cls is _Property:
        scalar(result)
        require(m.accesses, "no descriptor action")
    certificate = _certify(m, source, fn, result)
    for step in m.instructions:
        require((step.host.name, step.target.name, step.start[0]) in certificate.calls,
                "incomplete source trace")
    return certificate, _identity(fn), tuple(sorted(m.instructions))


_REFUSALS = (Unknown, Raised, ArithmeticError, LookupError, RecursionError, TypeError, SyntaxError,
             ValueError, OSError, AttributeError)


def prove(out, module: str, entry: str, fuel: int):
    require(type(fuel) is int and 0 < fuel <= 16384, "proof budget")
    require(all(type(k) is str and k.isidentifier() for k in (module, entry)), "entry name")
    require(not out.syntax_residuals and not out.pt_solver._budget_exhausted, "incomplete analysis")
    root = Path(out.project_root)
    snap = out._publication.snapshot
    source = _compiled(root, snap.hashes, snap.files)
    require(module in snap.hashes, "foreign module")
    trees, digest = snapshot(root)
    require(source == digest and set(trees) == set(snap.hashes), "different compilation")
    _guard(trees)
    for cls in (_Ordinary, _Property):
        try:
            return _attempt(cls, root, trees, source, module, entry, fuel)
        except _REFUSALS:
            continue
    raise Unknown("no completed source proof")


def current(out, receipt: Invocation) -> bool:
    """Validate consumed data again at the publication boundary."""
    try:
        root = Path(out.project_root)
        snap = out._publication.snapshot
        digest = _compiled(root, snap.hashes, snap.files)
        if snapshot(root)[1] != digest:
            return False
        inputs = Inputs(root)
        for name, expected in receipt.data_digests:
            inputs.read(name)
            if sha256(inputs.used[name]).hexdigest() != expected:
                return False
        return inputs.seal(digest) == receipt.digest
    except _REFUSALS:
        return False
