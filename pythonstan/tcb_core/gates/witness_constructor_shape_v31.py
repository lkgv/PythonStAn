"""One possible Python binding for a terminal initializer hypothesis.

The witness describes only counts, keyword names and an ordinary signature.
It never supplies a value, changes an argument or removes a residual port.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind


@dataclass(frozen=True, slots=True)
class Expansion:
    kind: str
    size: int = 0
    keys: frozenset[str] = frozenset()
    open: bool = False
    excluded: frozenset[str] = frozenset()


UNKNOWN = Expansion("unknown", open=True)
IMPOSSIBLE = Expansion("invalid")
EMPTY = Expansion("mapping")


def _overlay(left, right):
    if left.kind not in ("unknown", "mapping") or right.kind not in ("unknown", "mapping"):
        return IMPOSSIBLE
    return Expansion(
        "mapping",
        keys=left.keys | right.keys,
        open=left.open or right.open,
        excluded=left.excluded & right.excluded
        if left.open and right.open
        else left.excluded
        if left.open
        else right.excluded,
    )


def _text(x):
    return x.value if isinstance(x, ast.Constant) and type(x.value) is str else None


class Shapes:
    def __init__(self, index, unit, inputs=()):
        self.i = index
        self.unit = unit
        self.inputs = dict(inputs)

    def _updates(self, key, result, use, depth):
        """Track simple guaranteed mapping additions before forwarding."""
        fn = self.i.trees[self.unit.scope_id]
        for stmt in fn.body if isinstance(getattr(fn, "body", None), list) else ():
            if _span(stmt)[2:] > _span(use)[:2]:
                break
            if isinstance(stmt, ast.Assign):
                for lhs in stmt.targets:
                    if (
                        isinstance(lhs, ast.Subscript)
                        and isinstance(lhs.value, ast.Name)
                        and lhs.value.id == key
                    ):
                        item = _text(lhs.slice)
                        if item is None:
                            return IMPOSSIBLE
                        result = _overlay(result, Expansion("mapping", keys=frozenset({item})))
            if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                continue
            call = stmt.value
            if (
                not isinstance(call.func, ast.Attribute)
                or not isinstance(call.func.value, ast.Name)
                or call.func.value.id != key
            ):
                continue
            label = call.func.attr
            if label == "update":
                supplied = self._mapping(call, depth + 1)
                result = _overlay(result, supplied)
            elif label == "clear":
                result = EMPTY
            else:
                return IMPOSSIBLE
        return result

    def _mapping(self, call, depth):
        if len(call.args) > 1 or depth > 6:
            return IMPOSSIBLE
        info = EMPTY
        if call.args:
            arg = call.args[0]
            if isinstance(arg, (ast.Starred, ast.Constant)):
                return IMPOSSIBLE
            info = _overlay(info, self.hint(arg, depth + 1))
        supplied = set()
        for item in call.keywords:
            add = (
                self.hint(item.value, depth + 1)
                if item.arg is None
                else Expansion("mapping", keys=frozenset({item.arg}))
            )
            if supplied & add.keys:
                return IMPOSSIBLE
            supplied.update(add.keys)
            info = _overlay(info, add)
        return info

    def hint(self, value, depth=0):
        """Preserve known literal restrictions across direct argument transfer."""
        if depth > 6:
            return IMPOSSIBLE
        if isinstance(value, ast.Constant):
            return IMPOSSIBLE
        if isinstance(value, (ast.Tuple, ast.List)):
            if any(isinstance(n, ast.Starred) for n in value.elts):
                return IMPOSSIBLE
            return Expansion("sequence", size=len(value.elts))
        if isinstance(value, ast.Dict):
            item = EMPTY
            for k, v in zip(value.keys, value.values, strict=True):
                if k is None:
                    item = _overlay(item, self.hint(v, depth + 1))
                elif (text := _text(k)) is None:
                    return IMPOSSIBLE
                else:
                    item = _overlay(item, Expansion("mapping", keys=frozenset({text})))
            return item
        if isinstance(value, ast.Name):
            key = value.id
            sig = self.unit.param_sig
            fallback = self.inputs.get(key)
            if sig and fallback is None:
                if key == sig.kwarg_name:
                    fallback = Expansion(
                        "mapping",
                        open=True,
                        excluded=frozenset((*sig.pos_or_kw_params, *sig.kwonly_params)),
                    )
                elif key == sig.vararg_name:
                    fallback = Expansion("sequence", open=True)
                elif key in (*sig.posonly_params, *sig.pos_or_kw_params, *sig.kwonly_params):
                    fallback = UNKNOWN
            prior = self.i.assignment(self.unit, key, value)
            if prior:
                rhs, _ = prior
                if (
                    isinstance(rhs, ast.IfExp)
                    and isinstance(rhs.test, ast.UnaryOp)
                    and isinstance(rhs.test.op, ast.Not)
                    and isinstance(rhs.test.operand, ast.Name)
                    and rhs.test.operand.id == key
                    and isinstance(rhs.orelse, ast.Name)
                    and rhs.orelse.id == key
                ):
                    value1 = self.hint(rhs.body, depth + 1)
                    if fallback == IMPOSSIBLE or fallback == EMPTY:
                        result = value1
                    elif (
                        fallback
                        and fallback.kind == "mapping"
                        and (fallback.keys or value1 == EMPTY)
                    ):
                        result = fallback
                    else:
                        result = UNKNOWN
                else:
                    result = self.hint(rhs, depth + 1)
            elif self.i.w.binding.get((self.unit.scope_id, key)):
                return IMPOSSIBLE
            else:
                result = fallback or IMPOSSIBLE
            return self._updates(key, result, value, depth)
        if isinstance(value, ast.Call):
            if isinstance(value.func, ast.Name) and value.func.id == "dict":
                if not self.i.builtin(self.unit, "dict"):
                    return IMPOSSIBLE
                return self._mapping(value, depth + 1)
            if isinstance(value.func, ast.Name) and value.func.id in ("tuple", "list"):
                if (
                    not self.i.builtin(self.unit, value.func.id)
                    or value.keywords
                    or len(value.args) > 1
                ):
                    return IMPOSSIBLE
                return self.hint(value.args[0], depth + 1) if value.args else Expansion("sequence")
            return UNKNOWN
        if isinstance(value, (ast.Attribute, ast.Subscript, ast.IfExp, ast.BoolOp)):
            return UNKNOWN
        return IMPOSSIBLE

    def feed(self, target, values, keywords=(), *, bound):
        """Rebind a known tuple or direct call and transfer only source positions."""
        if len(values) + len(keywords) > 96:
            return
        labels = tuple((k, i + len(values)) for i, (k, _) in enumerate(keywords))
        if any(k is None for k, _ in labels):
            return
        shape = (tuple(range(len(values))), labels)
        plan = bind(target, None, None, shape, bound=bound)
        if not plan:
            return
        supplied = (*values, *(v for _, v in keywords))
        return tuple((i, key, supplied[i]) for i, key in plan[1])

    def feasible(self, member, st, node, partial=()):
        """Return the kind of feasible shape, never a call or an actual value."""
        sig = member.scope.param_sig
        if not sig:
            return
        if not partial and (given := arguments(st)) is not None:
            return "direct" if bind(member, st, None, given) is not None else None
        size = 0
        names = set()
        uncertain_pos = uncertain_map = False
        blocked = set()
        for owner, call, offset in (*partial, (self.unit.scope_id, node, 0)):
            frame = self if owner == self.unit.scope_id else Shapes(self.i, self.i.w.units[owner])
            current = set()
            for arg in call.args[offset:]:
                if not isinstance(arg, ast.Starred):
                    size += 1
                    continue
                hint = frame.hint(arg.value)
                if hint.kind not in ("sequence", "unknown") or (hint.open and uncertain_pos):
                    return
                size += hint.size
                uncertain_pos |= hint.open
            for kw in call.keywords:
                if kw.arg is not None:
                    if kw.arg in current:
                        return
                    current.add(kw.arg)
                    continue
                hint = frame.hint(kw.value)
                if hint.kind not in ("mapping", "unknown") or hint.keys & current:
                    return
                current.update(hint.keys)
                if hint.open:
                    if uncertain_map:
                        return
                    uncertain_map = True
                    blocked.update(hint.excluded)
            # A later invocation overrides a partial's stored keyword.
            names.update(current)
        if size + len(names) > 96:
            return
        positional = (*sig.posonly_params, *sig.pos_or_kw_params)
        necessary = {*positional, *sig.kwonly_params} - {k for k, _ in sig.default_init_vars}
        upper = min(max(0, len(positional) - size - 1), 16) if uncertain_pos else 0
        for added in range(upper + 1):
            missing = necessary - set(positional[: size + 1 + added]) - names
            if missing and (
                not uncertain_map or missing & blocked or missing.intersection(sig.posonly_params)
            ):
                continue
            sample = ((None,) * (size + added), tuple((k, None) for k in sorted(names | missing)))
            if bind(member, st, None, sample) is not None:
                if uncertain_pos and uncertain_map:
                    return "conditional_packs"
                if uncertain_pos:
                    return "conditional_star"
                if uncertain_map:
                    return "conditional_keywords"
                return "known_pack"
