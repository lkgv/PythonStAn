"""Check whether __new__ captures its class or allocates a normal instance."""

from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import need, possible, receipt
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Token,
    _span,
    first,
    ir,
    terminal,
    unique,
)
from pythonstan.tcb_core.ir_ops import BinOpKind, IRBinOp


@dataclass(frozen=True, slots=True)
class Guard:
    key: str | None
    capture_present: bool
    test_site: int | None
    capture_site: int | None
    allocator: int | None
    dispatch: str
    proof: Token

    def at(self, shape, capturing):
        possible(
            self.capture_site is not None if capturing else self.allocator is not None,
            "allocation_only" if capturing else "repeated_capture",
        )
        if self.key is None:
            return shape
        return shape.conditioned(self.key, self.capture_present == capturing, self.test_site)


def _body(nodes):
    return [
        n
        for n in nodes
        if not (
            isinstance(n, ast.Expr)
            and isinstance(n.value, ast.Constant)
            and type(n.value.value) is str
        )
    ]


def _returned(index, fn, node):
    need(isinstance(node, ast.Return) and isinstance(node.value, ast.Call), "allocator_result")
    ret = unique([op for op in index.returns[fn.scope_id] if _span(op) == _span(node)])
    need(ret, "allocator_return")
    call = index.defined(fn, ret.value_var)
    need(
        terminal(call)
        and index.call(fn, call) is node.value
        and index.pos[call.stmt_id] < index.pos[ret.stmt_id],
        "allocator_result",
    )
    return call, ret


def _allocates(index, fn, call):
    """Recognize exactly object.__new__(cls) or a lexically owned super call."""
    if call.pos_args != ((first(fn), False),) or call.kw_args:
        return None
    fnattr = index.defined(fn, call.func_var)
    if not isinstance(fnattr, ir.IRLoadAttr) or fnattr.attr_name != "__new__":
        return None
    base = index.defined(fn, fnattr.base_var)
    if terminal(base):
        func = index.symbol(fn, base.func_var, base.stmt_id)
        need(
            func and func.kind == "builtin" and func.name == "super" and not base.kw_args,
            "shadowed_super",
        )
        if base.pos_args:
            need(
                len(base.pos_args) == 2
                and not base.pos_args[0][1]
                and base.pos_args[1] == (first(fn), False),
                "wrong_super_receiver",
            )
            cls = index.symbol(fn, base.pos_args[0][0], base.stmt_id)
            need(
                cls and cls.kind == "class" and cls.name == index.owner(fn).qualname,
                "wrong_super_class",
            )
        return "super", receipt("super", base.stmt_id, index.owner(fn).qualname)
    obj = index.symbol(fn, fnattr.base_var, fnattr.stmt_id)
    if obj and obj.kind == "builtin" and obj.name == "object":
        return "object", receipt("object-allocator", fnattr.stmt_id, "object.__new__")
    return None


def inspect_new(index, method):
    fn = method.fn
    need(method.binding in ("method", "staticmethod") and first(fn), "allocator_binding")
    need(not index.writes.get((fn.scope_id, first(fn))), "reassigned_class")
    node = index.lens.defs.get(fn.qualname)
    need(node and isinstance(node.node, ast.FunctionDef), "allocator_ast")
    body = _body(node.node.body)
    need(1 <= len(body) <= 2, "allocator_protocol")
    key = None
    predicate = None
    if isinstance(body[0], ast.If):
        branch = body[0]
        yes = _body(branch.body)
        no = _body(branch.orelse or body[1:])
        need(
            len(yes) == len(no) == 1 and not (branch.orelse and len(body) > 1), "allocator_branches"
        )
        test = branch.test
        need(
            isinstance(test, ast.Compare)
            and len(test.ops) == len(test.comparators) == 1
            and isinstance(test.ops[0], (ast.In, ast.NotIn))
            and isinstance(test.left, ast.Constant)
            and type(test.left.value) is str
            and isinstance(test.comparators[0], ast.Name),
            "unproved_guard",
        )
        key = test.left.value
        sig = fn.param_sig
        need(
            test.comparators[0].id == sig.kwarg_name
            and key not in (*sig.pos_or_kw_params, *sig.kwonly_params),
            "guard_not_extra",
        )
        compare = unique(
            [op for op in fn.stmts if isinstance(op, IRBinOp) and _span(op) == _span(test)]
        )
        present = isinstance(test.ops[0], ast.In)
        need(
            compare
            and compare.op is (BinOpKind.IN if present else BinOpKind.NOT_IN)
            and compare.right_var == sig.kwarg_name,
            "guard_operator",
        )
        literal = index.defined(fn, compare.left_var)
        need(
            isinstance(literal, ir.IRAssignConst)
            and literal.lit_val == key
            and _span(literal) == _span(test.left),
            "guard_literal",
        )
        jump = unique(
            [
                op
                for op in fn.stmts
                if isinstance(op, ir.IRJumpCond) and op.cond_var == compare.target
            ]
        )
        need(jump and _span(jump) == _span(branch), "guard_branch")
        predicate = compare.stmt_id
        alternatives = ((yes[0], present), (no[0], not present))
    else:
        need(len(body) == 1, "allocator_protocol")
        alternatives = ((body[0], False),)
    capture = None
    allocation = None
    dispatch = ""
    condition = False
    proof = method.proof
    for ret_node, when in alternatives:
        op, ret = _returned(index, fn, ret_node)
        alloc = _allocates(index, fn, op)
        if alloc:
            need(allocation is None, "ambiguous_allocator")
            allocation = op.stmt_id
            dispatch, via = alloc
            proof = proof.via(via).hop("allocate", op.stmt_id, "builtins.object.__new__")
        else:
            need(capture is None, "ambiguous_capture")
            candidate = index.symbol(fn, op.func_var, op.stmt_id)
            need(candidate and candidate.kind == "class", "unknown_allocator_return")
            capture = op.stmt_id
            condition = when
            proof = proof.via(candidate).hop("capture-call", op.stmt_id, candidate.name)
        proof = proof.hop("return", ret.stmt_id, fn.qualname)
    return Guard(key, condition, predicate, capture, allocation, dispatch, proof)


def checked_guard(index, cls, method):
    guard = index.guards.get(method.fn.scope_id)
    if guard is None:
        guard = inspect_new(index, method)
        # The runtime C3 may differ between subclasses. Only cache the
        # lexical branch evidence shared by this definition.
        guard = Guard(
            guard.key,
            guard.capture_present,
            guard.test_site,
            guard.capture_site,
            guard.allocator,
            guard.dispatch,
            guard.proof._replace(
                path=tuple(step for step in guard.proof.path if step not in method.proof.path)
            ),
        )
        index.guards[method.fn.scope_id] = guard
    if guard.dispatch == "super":
        next_method = index.member(cls, "__new__", after=method.owner)
        need(not next_method, "intervening_allocator")
    return guard
