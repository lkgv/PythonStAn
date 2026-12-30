"""Keep Python predicates out of SMT when their semantics can escape modeling."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Final

from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor,
    AtomId,
    AtomKind,
    SessionInternTable,
)
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.local_refine.local_state import AllocCount
from pythonstan.utils.immutable_map import ImmutableMap

_SINGLETON_KINDS: Final = frozenset(
    (AtomKind.CONST_NONE, AtomKind.CONST_BOOL, AtomKind.CLASS, AtomKind.FUNCTION, AtomKind.MODULE)
)
_TYPE_HOOKS: Final = frozenset(
    ("__instancecheck__", "__subclasscheck__", "_is_runtime_protocol", "abc_registered")
)
_COMPARISON_HOOKS: Final = frozenset(("__eq__", "__ne__", "__bool__", "__len__"))
_FLOAT_TYPES: Final = frozenset(("float", "builtins.float", "decimal.Decimal", "numpy.floating"))


class ExemptionKind(Enum):
    """The reason a predicate must keep its original branch alternatives."""

    NONE = "none"
    UNCLOSED_OR_HEURISTIC = "unclosed_or_heur"
    DYNAMIC_TYPE_HOOK = "dynamic_type_hook"
    NAN_OR_NONSINGLETON_ID = "nan_or_id"
    EFFECTFUL_CMP_OR_BOOL = "effectful_cmp_or_bool"


@dataclass(frozen=True, slots=True)
class ExemptionVerdict:
    """Report whether a predicate is exempt and whether truth testing can raise."""

    exempted: bool
    kind: ExemptionKind
    may_raise_in_bool_ctx: bool


def is_singleton_identity_safe(atom: AtomDescriptor, count: AllocCount) -> bool:
    """Recognize only identities guaranteed to denote a singleton."""
    return atom.kind in _SINGLETON_KINDS or (
        atom.kind is AtomKind.INSTANCE and count is AllocCount.ONE
    )


def _has_value_hazard(
    pred_kind: str,
    vals: Sequence[ProductLatticeVal],
    intern: SessionInternTable,
    counts: ImmutableMap[AtomId, AllocCount],
) -> bool:
    for value in vals:
        for aid in value.v_exact:
            atom = intern.get_atom(AtomId(aid))
            if atom.kind is AtomKind.CONST_FLOAT or atom.class_qualname in _FLOAT_TYPES:
                return True
            if pred_kind in {"is", "is_not"}:
                count = counts.get(AtomId(aid), AllocCount.OMEGA)
                assert count is not None
                if not is_singleton_identity_safe(atom, count):
                    return True
    return False


def check_predicate_safety_exemption(
    pred_kind: str,
    operand_vals: Sequence[ProductLatticeVal],
    target_cls_hooks: frozenset[str],
    operand_cls_hooks: frozenset[str],
    intern: SessionInternTable,
    alloc_counts: ImmutableMap[AtomId, AllocCount],
) -> ExemptionVerdict:
    """Check provenance, type hooks, identity and NaN, and effectful comparison."""
    if any(not val.is_closed_exact() for val in operand_vals):
        return ExemptionVerdict(True, ExemptionKind.UNCLOSED_OR_HEURISTIC, False)
    if pred_kind in {"isinstance", "issubclass"} and not target_cls_hooks.isdisjoint(_TYPE_HOOKS):
        return ExemptionVerdict(True, ExemptionKind.DYNAMIC_TYPE_HOOK, False)
    if _has_value_hazard(pred_kind, operand_vals, intern, alloc_counts):
        return ExemptionVerdict(True, ExemptionKind.NAN_OR_NONSINGLETON_ID, False)
    if not operand_cls_hooks.isdisjoint(_COMPARISON_HOOKS):
        return ExemptionVerdict(True, ExemptionKind.EFFECTFUL_CMP_OR_BOOL, True)
    return ExemptionVerdict(False, ExemptionKind.NONE, False)
