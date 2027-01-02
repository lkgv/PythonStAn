"""Read-only interference obligations for a physical, exact receiver path.

Use a current ProofIndex and one mutable Watch (a plain slot-to-value dict
suffices). No route set is required. These checks retain all open ports and
never allocate solver identities. A caller still proves the actual receiver,
route, initializer, producer, descriptor or method selection and call binding.
An uncertain check raises Refused, with no authority to close or publish.
"""
from __future__ import annotations

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    property_guard_v31 as guard,
    property_integrity_v31 as integrity,
    property_order_v31 as mro,
    property_setter_v31 as setter,
)
from pythonstan.tcb_core.gates.proof_index_v31 import ProofIndex, Watch
from pythonstan.tcb_core.gates.recent_object_v31 import require


def order(ctx: ProofIndex, name: str, watch: Watch) -> tuple[str, ...]:
    """Return the complete signed C3 order, excluding the implicit object root."""
    require(not ctx.s._budget_exhausted and ctx.s.settled_publication() is not None)
    require(name in ctx.lens.classes and name not in ctx.lens.ambiguous)
    seq = mro.order(ctx, name, watch, strict=True)
    require(seq and seq[0] == name)
    integrity.validate(ctx, seq, None, watch, strict=True)
    return seq


def _check(ctx, seq, label, watch):
    require(seq and isinstance(label, str) and label.isidentifier())
    # Reconstruct rather than trusting a caller-provided MRO or a cached prefix.
    require(order(ctx, seq[0], watch) == seq)
    setter.check(ctx, seq, label)


def member(ctx: ProofIndex, seq: tuple[str, ...], label: str, watch: Watch) -> None:
    """Exclude member replacements. The caller selects the signed declaration."""
    _check(ctx, seq, label, watch)
    integrity.validate(ctx, seq, label, watch, strict=True)


def field(
    ctx: ProofIndex,
    seq: tuple[str, ...],
    label: str,
    watch: Watch,
    *,
    expected: ir.IRStoreAttr | None = None,
) -> ir.IRStoreAttr:
    """Find the unique signed self store. Reject all open competing receivers."""
    _check(ctx, seq, label, watch)
    require(not label.startswith("__") and guard.literal_default(ctx, seq, label, watch))
    integrity.validate(ctx, seq, label, watch, field=True, strict=True)
    store = guard.unique(ctx, label, seq, watch, strict=True)
    require(expected is None or expected is store)
    return store
