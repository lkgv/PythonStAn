"""Reflection hazards from physical names and a possible common receiver.

This pass only withdraws an unreachability certificate. A string fragment
cannot establish invocation, resolve the method, or supply type information.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops

REASON = "computed name on a possible receiver"


@dataclass(frozen=True, slots=True)
class NamePattern:
    head: str
    tail: str
    whole: bool = False

    def matches(self, name: str) -> bool:
        if self.whole:
            return name == self.head
        return (
            bool(self.head or self.tail)
            and len(name) >= len(self.head) + len(self.tail)
            and name.startswith(self.head)
            and name.endswith(self.tail)
        )


def _origin(local, var):
    """Follow a short, single-definition copy chain in this method."""
    for _ in range(6):
        seq = local.get(var)
        if not seq or len(seq) != 1:
            return None
        st = seq[0]
        if not isinstance(st, ir.IRCopyVar):
            return st
        var = st.source
    return None


def _literal(local, name):
    value = _origin(local, name)
    if isinstance(value, ir.IRAssignConst) and isinstance(value.lit_val, str):
        return value.lit_val
    return None


def _receiver(local, root, name):
    if name == root:
        return True
    source = _origin(local, name)
    if isinstance(source, ir.IRLoadAttr):
        return source.attr_name == "__class__" and source.base_var == root
    return (
        isinstance(source, ir.IRCallStmt)
        and source.func_var == "type"
        and source.pos_args == ((root, False),)
        and not source.kw_args
    )


def _binary(local, stmt):
    left = _literal(local, stmt.left_var)
    if stmt.op is ops.BinOpKind.MOD and left and left.count("%") == 1:
        for token in ("%s", "%r", "%d"):
            if token in left:
                head, tail = left.split(token)
                return NamePattern(head, tail)
    if stmt.op is ops.BinOpKind.ADD:
        right = _literal(local, stmt.right_var)
        if left is not None and right is not None:
            return NamePattern(left + right, "", True)
        return NamePattern(left or "", right or "")
    return None


def _pattern(local, key):
    stmt = _origin(local, key)
    if isinstance(stmt, ops.IRBinOp):
        return _binary(local, stmt)
    if isinstance(stmt, ir.IRAssignConst) and isinstance(stmt.lit_val, str):
        return NamePattern(stmt.lit_val, "", True)
    if not isinstance(stmt, ir.IRCallStmt) or stmt.func_var != "$opaque_JoinedStr":
        return None
    parts = [_literal(local, value) for value, star in stmt.pos_args if not star]
    if not parts or len(parts) != len(stmt.pos_args):
        return None
    if all(x is not None for x in parts):
        return NamePattern("".join(x for x in parts if x is not None), "", True)
    return NamePattern(parts[0] or "", parts[-1] or "")


def _lookups(unit):
    signature = unit.param_sig
    if signature is None:
        return
    args = (*signature.posonly_params, *signature.pos_or_kw_params)
    if not args:
        return
    calls = [
        st
        for st in unit.stmts
        if isinstance(st, ir.IRCallStmt)
        and st.func_var == "getattr"
        and len(st.pos_args) in (2, 3)
        and not any(star for _, star in st.pos_args)
        and not st.kw_args
    ]
    if not calls:
        return
    local = defaultdict(list)
    for st in unit.stmts:
        if name := getattr(st, "target", None):
            local[name].append(st)
    for call in calls:
        base, key = call.pos_args[:2]
        if _receiver(local, args[0], base[0]):
            match = _pattern(local, key[0])
            if match and (match.head or match.tail):
                yield match


def hazards(units, owners, subclasses):
    """An inherited lookup can select a sibling method in a common subclass."""
    patterns = defaultdict(set)
    for unit in units:
        if unit.kind is not ir.ScopeKind.FUNCTION:
            continue
        owner = owners.get(canonical_call_pair("", unit.qualname)[1])
        if owner:
            for selector in _lookups(unit):
                for receiver in subclasses.get(owner, (owner,)):
                    patterns[receiver].add(selector)
    if not patterns:
        return {}
    result = {}
    for q, cls in owners.items():
        if not cls:
            continue
        name = q.rsplit(".", 1)[-1]
        if any(
            selector.matches(name)
            for receiver in subclasses.get(cls, (cls,))
            for selector in patterns.get(receiver, ())
        ):
            result[q] = REASON
    return result
