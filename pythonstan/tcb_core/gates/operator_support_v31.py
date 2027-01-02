"""Revision-local physical evidence for an additive operator witness.

Read existing, live, bit-zero native records only. A signed declaration or a
route is never itself a receiver. No slot interning, update or frame activation.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.registry_guard_v31 import require, single
from pythonstan.tcb_core.global_base.constraints_stmts import ConstraintKind
from pythonstan.tcb_core.lattice import intern_table as ids


@dataclass(frozen=True, slots=True)
class Cell:
    slot: int
    positives: frozenset[int]
    opened: bool


@dataclass(frozen=True, slots=True)
class Invocation:
    site: int
    host: int
    src: int
    dst: int | None
    pos: tuple
    kw: tuple


class Reader:
    """Projection shared by the discovery and replay checks for one publication."""

    def __init__(self, ctx, counts):
        self.ctx = ctx
        self.s = ctx.s
        self.counts = counts
        self.calls = defaultdict(list)
        self.stores = defaultdict(list)
        self.loads = defaultdict(list)
        for item in self.s._dynamic:
            counts["operator_dynamic_rows"] += 1
            if item.kind is ConstraintKind.CALL:
                self.calls[item.stmt_id].append(item)
            elif item.kind is ConstraintKind.LOAD_ATTR:
                self.loads[item.stmt_id].append(item)
            elif item.kind is ConstraintKind.STORE_ATTR:
                self.stores[item.member_name].append(item)

    def definition(self, unit):
        require(self.ctx.signed(unit.qualname) is unit, "unsigned")

    def scope(self, unit):
        uid = unit.scope_id
        f = self.s._frames
        require(self.ctx.signed(unit.qualname) is unit, "unsigned")
        require(uid not in f.scopes and uid not in f.external and uid not in f.active, "frame")

    def cell(self, desc, *, optional=False):
        intern = self.s._intern
        idx = intern._slot_map.get(desc)
        if idx is None and optional:
            return None
        require(idx is not None and intern.get_slot(idx) == desc, "missing_slot")
        return self.read(idx)

    def read(self, idx):
        self.counts["operator_slot_reads"] += 1
        s = self.s
        require(idx is not None and not s._intern.get_slot(idx).version_tag, "version")
        require(idx not in s._frames.mapping and s._frames.public_peer(idx) is None, "split")
        require(idx not in s._suspended_coarse_edges, "suspended")
        val = s._slot(idx)
        require(not val.v_heur, "mixed")
        return Cell(idx, frozenset(val.v_exact), bool(val.omega_open))

    def atom(self, token):
        a = self.s._intern.get_atom(token)
        return a.kind.name, a.qualname, a.alloc_stmt_id, a.class_qualname

    def actual(self, unit, site):
        self.counts["operator_call_reads"] += 1
        s = self.s
        item = single(self.calls.get(site, ()), "native_call")
        require(item.scope_id == unit.scope_id and not item.provenance_bit, "foreign_call")
        require(not item.synthetic_entry and item.generator_body is None, "synthetic_call")
        require(site not in s._operator_sites, "synthetic_operator")
        require(s._frames.live(item) and not s._frames.conditional(item), "inactive_call")
        require(item.anchor_slot == item.dst_slot, "destination_anchor")
        return Invocation(site, item.scope_id, item.src_slot, item.dst_slot, item.pos_arg_slots, item.kw_arg_slots)

    def load(self, unit, st):
        self.counts["operator_load_reads"] += 1
        f = self.s._frames
        row = single(self.loads.get(st.stmt_id, ()), "native_load")
        require(row.scope_id == unit.scope_id and not row.provenance_bit and not row.synthetic_entry and
                f.live(row) and not f.conditional(row), "inactive_load")
        require(row.member_name == st.attr_name and row.src_slot == local(self, unit, st.base_var).slot,
                "load_receiver")
        anchor = self.cell(ids.make_anchor_slot_desc(st.stmt_id))
        require(row.dst_slot == row.anchor_slot == anchor.slot, "load_anchor")

    def supported(self, site, q):
        return any(edge.provenance == "Exact" and edge.callee_qualname == q
                   for edge in self.s._calls_by_stmt.get(site, ()))

    def constructed(self, token, cls):
        require(self.s._constructed_instances.get(token) == cls, "constructor_identity")

    def builtin(self, unit, name):
        blocked = self.s._builtin_blocks
        return (unit.module_qualname, name) not in blocked and ("*", name) not in blocked

    def mutation(self, token, label):
        for st in self.stores.get(label, ()):
            self.counts["operator_mutations"] += 1
            target = self.read(st.dst_slot)
            require(target.positives and not target.opened and token not in target.positives, "store_alias")


def var(reader, unit, label, *, optional=False):
    return reader.cell(ids.make_var_slot_desc(unit.scope_id, label), optional=optional)


def local(reader, unit, label):
    first = var(reader, unit, label, optional=True)
    second = reader.cell(ids.SlotDescriptor(ids.SlotKind.PARAM, unit.scope_id, label), optional=True)
    if second is not None and unit.param_sig:
        signature = unit.param_sig
        if label in (*signature.posonly_params, *signature.pos_or_kw_params, *signature.kwonly_params):
            # Refinement may allocate an extra, unused VAR descriptor. The
            # real PARAM is unambiguous only if that VAR is absent or bottom.
            require(first is None or not (first.positives or first.opened), "formal_alias")
            return second
    return single((x for x in (first, second) if x is not None), "operand_slot")


def pristine(reader, owner, labels):
    for label in (*labels, None):
        cell = reader.cell(ids.make_field_slot_desc(owner, label), optional=True)
        require(cell is None or (not cell.positives and not cell.opened), "field_interference")


def symbol(reader, unit, label, kind, qualified):
    cell = var(reader, unit, label)
    token = single(cell.positives, "symbol")
    require(not cell.opened and reader.atom(token)[:2] == (kind, qualified), "symbol_identity")
    return token


def check_call(reader, unit, st, args, kw, *, operator=False):
    """Replay the actual site, argument slots and producer. Do not copy their values."""
    site = st.stmt_id
    require(site not in unit.compiler_only_dispatch_ids, "compiler_only")
    current = reader.actual(unit, site)
    src = reader.cell(ids.make_call_target_slot_desc(site))
    require(src.slot == current.src, "callee_slot")
    pos = tuple((local(reader, unit, name).slot, False) for name in args)
    named = tuple((key, local(reader, unit, name).slot) for key, name in kw)
    require((pos, named) == (current.pos, current.kw), "operand_layout")
    if operator:
        require(current.dst is None and not src.positives and src.opened, "operator_shape")
        return src, None
    require(isinstance(st, ir.IRCallStmt) and st.generator_body is None and not st.subscript_delete,
            "explicit_call")
    dst = reader.cell(ids.make_anchor_slot_desc(site))
    require(dst.slot == current.dst, "producer_slot")
    return src, dst
