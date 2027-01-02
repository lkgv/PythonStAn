"""Resolve an otherwise untyped host formal through an actual call or type guard."""

from __future__ import annotations

import ast
from collections import defaultdict

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import Keywords

from pythonstan.tcb_core.gates.indirection_v31.installation_index import (
    SIMPLE,
    Failure,
    Shape,
    Token,
    _span,
    contains,
    first,
    ir,
    join,
    need,
    qlast,
    receipt,
    terminal,
    unique,
)
from pythonstan.tcb_core.gates.indirection_v31.installation_slots import Slots


class Inputs(Slots):
    def __init__(self, w):
        super().__init__(w)
        self.call_index = None
        self.invocations = {}

    def _entry(self, u):
        declaration = self.declaration.get(u.qualname)
        parent = self.owner(u)
        need(
            parent
            and isinstance(declaration, ir.IRFuncDef)
            and not declaration.is_async
            and not declaration.is_generator
            and first(u),
            "untyped_host",
        )
        if parent.kind is ir.ScopeKind.CLASS:
            d = unique(self.declarations.get((parent.qualname, declaration.target_var), ()))
            need(d and d.scope is u, "input_owner")
            mode, proof = self.direct(d)
            return mode, proof
        need(
            parent.kind is ir.ScopeKind.MODULE
            and not declaration.decorator_vars
            and self.defined(parent, declaration.target_var) is declaration,
            "input_host",
        )
        return "function", receipt("declaration", declaration.stmt_id, u.qualname)

    def _typed(self, u, formal, access):
        """A direct public input, positively tested by an unshadowed builtin.
        No union, negative predicate, inferred annotation, or conflicting
        control may substitute for the concrete class operand.
        """
        mode, method = self._entry(u)
        need(mode in ("function", "method", "classmethod", "staticmethod"), "guard_host")
        if mode in ("method", "classmethod"):
            need(formal != first(u), "guarded_receiver")
        decl = self.declaration[u.qualname]
        node = unique(self.func_spans.get((u.module_qualname, _span(decl)), ()))
        need(node and not self.writes.get((u.scope_id, formal)), "guard_formal")
        hits = []
        for stmt in node.body:
            if not isinstance(stmt, ast.If) or not isinstance(stmt.test, ast.Call):
                continue
            if not any(
                contains(item, access)
                and isinstance(item, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Return, ast.Raise))
                for item in stmt.body
            ):
                continue
            if any(
                isinstance(
                    child,
                    (
                        ast.IfExp,
                        ast.BoolOp,
                        ast.Lambda,
                        ast.ListComp,
                        ast.SetComp,
                        ast.DictComp,
                        ast.GeneratorExp,
                    ),
                )
                and contains(child, access)
                for child in ast.walk(stmt)
            ):
                continue
            expr = stmt.test
            if not (
                isinstance(expr.func, ast.Name)
                and expr.func.id == "isinstance"
                and len(expr.args) == 2
                and not expr.keywords
                and isinstance(expr.args[0], ast.Name)
                and expr.args[0].id == formal
                and isinstance(expr.args[1], (ast.Name, ast.Attribute))
            ):
                continue
            pred = unique([x for x in u.stmts if terminal(x) and _span(x) == _span(expr)])
            jump = unique(
                [x for x in u.stmts if isinstance(x, ir.IRJumpCond) and _span(x) == _span(stmt)]
            )
            if not pred or not jump or pred.target != jump.cond_var:
                continue
            if (
                not self.builtin(u, pred.func_var, "isinstance")
                or len(pred.pos_args) != 2
                or pred.kw_args
            ):
                continue
            if self.root(u, pred.pos_args[0][0], pred.stmt_id)[0] != formal:
                continue
            if not self.pos[pred.stmt_id] < self.pos[jump.stmt_id] < self.pos[access.stmt_id]:
                continue
            candidate = self.symbol(u, pred.pos_args[1][0], pred.stmt_id)
            if not candidate or candidate.kind != "class" or candidate.name not in self.classes:
                continue
            plan = self.order(candidate.name)
            if any(self.declaration[q].metaclass_var for q in plan.names if q in self.classes):
                continue
            if any(q not in SIMPLE and q not in self.classes for q in plan.names):
                continue
            # A contradictory earlier test on this formal is not positive evidence.
            earlier = [n for n in node.body if n.lineno < stmt.lineno]
            if any(
                isinstance(z, (ast.If, ast.Assert, ast.Raise, ast.Return))
                and any(isinstance(n, ast.Name) and n.id == formal for n in ast.walk(z))
                for z in earlier
            ):
                continue
            result = Token("object", candidate.name).via(candidate, plan.proof, method)
            result = result.hop("guard-operand", pred.stmt_id, u.qualname + "." + formal)
            result = result.hop("guard-class", pred.stmt_id, candidate.name)
            hits.append(
                result.hop(
                    "positive-branch", jump.stmt_id, candidate.name, "guarded-input", "nominal-host"
                )
            )
        value = unique(hits)
        need(value, "unresolved_input_guard")
        return value

    def _calls(self, label):
        if self.call_index is None:
            self.call_index = defaultdict(list)
            for u, op in self.calls:
                if not op.pos_args and not op.kw_args:
                    continue
                source = self.defined(u, op.func_var)
                direct = op.func_var
                if isinstance(source, ir.IRLoadAttr):
                    direct = source.attr_name
                elif isinstance(source, ir.IRCopyVar):
                    direct = source.source
                elif isinstance(source, ir.IRImportStmt) and source.imported_symbol:
                    direct = source.imported_symbol
                self.call_index[direct].append((u, op))
        candidates = self.call_index.get(label, ())
        need(len(candidates) <= 128, "activation_budget")
        return candidates

    def _named_target(self, host, mode, u, op):
        need(
            u is not host and self.call(u, op) and op.stmt_id not in u.compiler_only_dispatch_ids,
            "foreign_activation",
        )
        if mode == "function":
            fn = self.symbol(u, op.func_var, op.stmt_id)
            need(
                fn and fn.kind == "function" and fn.name == host.qualname and fn.data is None,
                "other_function",
            )
            return None, fn
        at = self.defined(u, op.func_var)
        need(
            isinstance(at, ir.IRLoadAttr)
            and self.attr(u, at)
            and self.pos[at.stmt_id] < self.pos[op.stmt_id],
            "activation_location",
        )
        actor = self.read(u, at.base_var, at.stmt_id)
        need(actor.kind in ("object", "class") and actor.name in self.classes, "untyped_caller")
        if actor.kind == "object":
            need(not self.first_owner(actor.name, "__getattribute__")[0], "caller_intercept")
        m = self.member(actor.name, at.attr_name)
        need(m and m.fn is host and m.binding == mode, "other_handler")
        for owner in self.order(actor.name).names:
            self._untouched(owner, at.attr_name)
            need((owner, at.attr_name) not in self.edited, "competing_call_target")
            if owner == m.owner:
                break
        receiver = actor
        if mode == "classmethod":
            receiver = Token("class", actor.name)
        elif mode == "staticmethod":
            receiver = None
        else:
            need(actor.kind == "object", "unbound_activation")
        return receiver, join(actor, m.proof).hop(
            "entry-method", at.stmt_id, host.qualname, "callable-lookup"
        )

    def _activate(self, host, mode, formal, u, op):
        """Bind once to recover the exact raw source argument for this formal."""
        receiver, callee = self._named_target(host, mode, u, op)
        need(
            not any(star for _, star in op.pos_args) and all(k is not None for k, _ in op.kw_args),
            "spread_activation",
        )
        need(len(op.kw_args) == len({k for k, _ in op.kw_args}), "duplicate_activation")

        def tag(raw):
            return Token("input", raw)

        pos = tuple(tag(raw) for raw, _ in op.pos_args)
        kw = Keywords(tuple((k, tag(raw)) for k, raw in op.kw_args))
        frame = self.bind(host, receiver, Shape(pos, kw), op.stmt_id)
        arg = frame.get(formal)
        need(arg and arg.kind == "input", "missing_activation_operand")
        value = self.read(u, arg.name, op.stmt_id)
        need(value.kind in ("object", "class") and value.name in self.classes, "untyped_actual")
        proof = value.via(callee, frame.proof).hop("source-argument", op.stmt_id, arg.name)
        return proof.hop(
            "formal-activation",
            op.stmt_id,
            host.qualname + "." + formal,
            "caller-entry",
            "host-call",
        )

    def _from_calls(self, u, formal):
        key = u.scope_id, formal
        if key in self.invocations:
            result = self.invocations[key]
            need(result, "unconfirmed_entry")
            return result
        self.invocations[key] = None
        mode, _ = self._entry(u)
        need(
            u.scope_id not in self.controlled and not self.writes.get((u.scope_id, formal)),
            "conditional_activation",
        )
        if mode in ("method", "classmethod"):
            need(formal != first(u), "activation_receiver")
        alternatives = {}
        for caller, op in self._calls(qlast(u.qualname)):
            self.stats["checked_activations"] += 1
            try:
                proof = self._activate(u, mode, formal, caller, op)
            except Failure:
                continue
            self.stats["compatible_activations"] += 1
            prior = alternatives.get((proof.name, proof.kind))
            if prior is None or (len(proof.gaps), len(proof.path), proof.path) < (
                len(prior.gaps),
                len(prior.path),
                prior.path,
            ):
                alternatives[proof.name, proof.kind] = proof
        item = unique(tuple(alternatives.values()))
        need(item, "competing_or_unknown_input")
        self.invocations[key] = item
        return item

    def input_actor(self, u, op):
        try:
            return self.read(u, op.base_var, op.stmt_id)
        except Failure as ex:
            if ex.reason not in ("unknown_parameter", "receiver_owner", "noninstance_host"):
                raise
        formal, path = self.root(u, op.base_var, op.stmt_id)
        need(formal, "unmapped_input")
        if u.scope_id in self.controlled:
            token = self._typed(u, formal, op)
            self.stats["typed_inputs"] += 1
        else:
            token = self._from_calls(u, formal)
            self.stats["activated_inputs"] += 1
        return token.via(path)
