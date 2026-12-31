"""Normal-return postconditions of authenticated scalar builtins.

The postcondition does not certify termination, totality or lack of callbacks.
The normal path and its effect/exception flags stay independent.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Final
from types import MappingProxyType

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.builtin_summaries import BuiltinSummaryRule
from pythonstan.tcb_core.global_base.constraints_stmts import InclusionConstraint
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.adaptive_bitset import bitset_from_ints
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver as Engine


_BOOL: Final = Value(v_exact=bitset_from_ints((ids.FALSE_ATOM_ID, ids.TRUE_ATOM_ID)))
_INT: Final = Value.from_exact_atom(ids.INT_TOP_ID)
_STR: Final = Value.from_exact_atom(ids.STR_TOP_ID)
_SIGNATURES: Final = MappingProxyType({
    "builtins.isinstance": (2, 2, _BOOL),
    "builtins.issubclass": (2, 2, _BOOL),
    "builtins.callable": (1, 1, _BOOL),
    "builtins.hasattr": (2, 2, _BOOL),
    "builtins.bool": (0, 1, _BOOL),
    "builtins.len": (1, 1, _INT),
    "builtins.int": (0, 2, _INT),
    "builtins.str": (0, 3, _STR),
})


def blocked_names(units: tuple[ir.IRScopeUnit, ...]) -> set[tuple[str, str]]:
    """Exclude shadowed names, star imports and explicit builtin namespace mutation."""
    result: set[tuple[str, str]] = set()
    for unit in units:
        mod = unit.module_qualname
        for st in unit.stmts:
            if isinstance(st, ir.IRImportStmt) and st.imported_symbol == "*":
                result.add((mod, "*"))
            if isinstance(st, ir.IRStoreAttr):
                result.add(("*", st.attr_name))
            if unit.kind is ir.ScopeKind.MODULE:
                result.update((mod, name) for name in ir.stmt_write_vars(st))
            if "__builtins__" in ir.stmt_write_vars(st):
                result.add((mod, "*"))
    return result


def scalar_result(s: Engine, item: InclusionConstraint, rule: BuiltinSummaryRule) -> Value | None:
    if rule.qualname not in _SIGNATURES:
        return None
    if item.kw_arg_slots or any(star for _, star in item.pos_arg_slots):
        return None
    lo, hi, value = _SIGNATURES[rule.qualname]
    scope = s._scopes.get(item.scope_id)
    if scope is None or not lo <= len(item.pos_arg_slots) <= hi:
        return None
    desc = ids.AtomDescriptor(ids.AtomKind.BUILTIN_FUNC, rule.qualname)
    if not s._sole_canonical_builtin(item.src_slot, desc):
        return None
    mod, name = scope.module_qualname, rule.qualname.rpartition(".")[2]
    if not s._builtin_blocks.isdisjoint(((mod, "*"), (mod, name), ("*", name))):
        return None
    return value
