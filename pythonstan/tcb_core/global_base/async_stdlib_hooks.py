"""Stage-1 constraints for async context managers, ExitStack, and concurrency combinators."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from pythonstan.graph.cfg_model import ScopeId, StmtId
from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.global_base.constraints_imports import _module_unit
from pythonstan.tcb_core.global_base.constraints_stmts import ConstraintKind, InclusionConstraint
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal
from pythonstan.tcb_core.protocols import SymbolIndexView


@dataclass(slots=True)
class HookIndex:
    """Shared scope, import, and @asynccontextmanager lookup tables."""

    by_id: dict[ScopeId, ir.IRScopeUnit]
    by_qual: dict[str, ir.IRScopeUnit]
    modules: dict[str, ir.IRScopeUnit]
    symbols: SymbolIndexView
    intern: ids.SessionInternTable
    imports: dict[tuple[ScopeId, str], str] = field(default_factory=dict)
    defs: dict[tuple[ScopeId, str], ir.IRScopeUnit] = field(default_factory=dict)
    acms: dict[tuple[str, str], tuple[ir.IRScopeUnit, ids.AtomId]] = field(default_factory=dict)


def hook_var_slot(unit: ir.IRScopeUnit, name: str, idx: HookIndex) -> ids.SlotId:
    """Resolve a variable name in `unit` to its CELL, PARAM, or VAR slot."""
    cells = dict((*unit.cell_bindings, *unit.free_bindings))
    if (cid := cells.get(name)) is not None:
        return idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.CELL, cid, ""))
    s = unit.param_sig
    params = () if s is None else (*s.posonly_params, *s.pos_or_kw_params, *s.kwonly_params, s.vararg_name, s.kwarg_name)
    if name in params:
        return idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.PARAM, unit.scope_id, name))
    owner = _module_unit(unit, idx.symbols).scope_id if name in unit.global_vars else unit.scope_id
    return idx.intern.intern_slot(ids.SlotDescriptor(ids.SlotKind.VAR, owner, name))


def hook_const_strs(unit: ir.IRScopeUnit) -> dict[str, str]:
    """Collect single-assignment string constant locals in `unit`."""
    out: dict[str, str] = {}
    seen: set[str] = set()
    for st in unit.stmts:
        for w in ir.stmt_write_vars(st):
            if w not in seen and isinstance(st, ir.IRAssignConst) and isinstance(st.lit_val, str):
                out[w] = st.lit_val
            else:
                out.pop(w, None)
            seen.add(w)
    return out


def hook_copy_aliases(unit: ir.IRScopeUnit) -> dict[str, str]:
    """Follow simple IRCopyVar chains within `unit`."""
    aliases: dict[str, str] = {}
    for st in unit.stmts:
        if isinstance(st, ir.IRCopyVar) and not st.may_read_unbound:
            aliases[st.target] = aliases.get(st.source, st.source)
    return aliases


def _direct_hook_tag(
    unit: ir.IRScopeUnit, mod: ir.IRScopeUnit, cur: str, idx: HookIndex,
) -> str | None:
    imp = idx.imports.get((unit.scope_id, cur)) or idx.imports.get((mod.scope_id, cur))
    if imp is not None:
        return imp
    child = idx.defs.get((unit.scope_id, cur)) or idx.defs.get((mod.scope_id, cur))
    return f"project:{child.qualname}" if child is not None else None


def resolve_hook_tag(
    unit: ir.IRScopeUnit, var: str, aliases: Mapping[str, str],
    loads: Mapping[str, tuple[str, str]], idx: HookIndex,
) -> str | None:
    """Follow finite attribute chains, leaving cyclic or unknown bases unresolved."""
    mod = idx.modules.get(unit.module_qualname, unit)
    seen: set[str] = set()
    attrs: list[str] = []
    cur = aliases.get(var, var)
    while cur not in seen:
        seen.add(cur)
        tag = _direct_hook_tag(unit, mod, cur, idx)
        if tag is not None:
            for attr in reversed(attrs):
                clean = tag.removeprefix("project:")
                tag = f"project:{clean}.{attr}" if clean in idx.modules else f"{clean}.{attr}"
            return tag
        if (ld := loads.get(cur)) is None:
            return None
        attrs.append(ld[1])
        cur = aliases.get(ld[0], ld[0])
    # A flow-insensitive copy/load map can point back to itself on x = x.attr.
    return None


def emit_synthetic_func_call(
    site: StmtId, caller_sid: ScopeId, fn_unit: ir.IRScopeUnit,
    pos: tuple[tuple[ids.SlotId, bool], ...], kw: tuple[tuple[str | None, ids.SlotId], ...],
    dst: ids.SlotId | None, idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    """Emit a synthetic CALL to `fn_unit` using a negative synthetic site ID."""
    syn_site = StmtId(-200_000 - abs(int(site)) * 4 - (int(fn_unit.scope_id) % 3))
    fn_atom = idx.intern.intern_atom(ids.AtomDescriptor(ids.AtomKind.FUNCTION, fn_unit.qualname))
    cslot = idx.intern.intern_slot(ids.make_var_slot_desc(caller_sid, f"@hook_callee:{site}:{fn_unit.scope_id}"))
    out.append(InclusionConstraint(ConstraintKind.BASE_FACT, syn_site, caller_sid, None, cslot, ProductLatticeVal.from_exact_atom(fn_atom)))
    out.append(InclusionConstraint(ConstraintKind.CALL, site, caller_sid, cslot, dst, anchor_slot=dst, pos_arg_slots=pos, kw_arg_slots=kw))


def _emit_object_dunder_bridge(
    unit: ir.IRScopeUnit, st: ir.IRCallStmt, ld: tuple[str, str] | None,
    strs: Mapping[str, str], anc: ids.SlotId | None, slot: Callable[[str], ids.SlotId],
    out: list[InclusionConstraint],
) -> bool:
    if ld is None or ld[0] != "object" or "object" in unit.local_vars:
        return False
    key = strs.get(st.pos_args[1][0]) if len(st.pos_args) >= 2 else None
    if key is None:
        return True
    if ld[1] == "__setattr__" and len(st.pos_args) == 3:
        out.append(InclusionConstraint(ConstraintKind.STORE_ATTR, st.stmt_id, unit.scope_id, slot(st.pos_args[2][0]), slot(st.pos_args[0][0]), member_name=key))
    elif ld[1] == "__getattribute__" and len(st.pos_args) == 2 and anc is not None:
        out.append(InclusionConstraint(ConstraintKind.LOAD_ATTR, st.stmt_id, unit.scope_id, slot(st.pos_args[0][0]), anc, member_name=key, anchor_slot=anc))
    return True


def _emit_acm_invocation(
    unit: ir.IRScopeUnit, st: ir.IRCallStmt, tag: str | None, anc: ids.SlotId | None,
    slot: Callable[[str], ids.SlotId], idx: HookIndex, out: list[InclusionConstraint],
) -> bool:
    if tag is None or not tag.startswith("project:"):
        return False
    m_name, _, f_short = tag.removeprefix("project:").rpartition(".")
    acm = idx.acms.get((m_name, f_short))
    if acm is None:
        return False
    pos = tuple((slot(n), s) for n, s in st.pos_args)
    kw = tuple((k, slot(n)) for k, n in st.kw_args)
    emit_synthetic_func_call(st.stmt_id, unit.scope_id, acm[0], pos, kw, None, idx, out)
    if anc is not None:
        out.append(InclusionConstraint(ConstraintKind.BASE_FACT, st.stmt_id, unit.scope_id, None, anc, ProductLatticeVal.from_exact_atom(acm[1])))
    return True


def _emit_exit_stack_enter(
    unit: ir.IRScopeUnit, st: ir.IRCallStmt, is_async: bool, cm_s: ids.SlotId,
    anc: ids.SlotId | None, ex_site: StmtId, idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    ent_c = idx.intern.intern_slot(ids.make_var_slot_desc(unit.scope_id, f"@stack_ent:{st.stmt_id}"))
    out.append(InclusionConstraint(ConstraintKind.LOAD_ATTR, st.stmt_id, unit.scope_id, cm_s, ent_c, member_name="__aenter__" if is_async else "__enter__"))
    if not is_async:
        out.append(InclusionConstraint(ConstraintKind.CALL, st.stmt_id, unit.scope_id, ent_c, anc, anchor_slot=anc))
    else:
        out.append(InclusionConstraint(ConstraintKind.CALL, st.stmt_id, unit.scope_id, ent_c, None))
        if anc is not None:
            out.append(InclusionConstraint(ConstraintKind.LOAD_ATTR, st.stmt_id, unit.scope_id, cm_s, anc, member_name="$acm_yield"))
    ex_c = idx.intern.intern_slot(ids.make_call_target_slot_desc(ex_site))
    out.append(InclusionConstraint(ConstraintKind.LOAD_ATTR, ex_site, unit.scope_id, cm_s, ex_c, member_name="__aexit__" if is_async else "__exit__"))
    none_s = idx.intern.intern_slot(ids.make_var_slot_desc(unit.scope_id, f"@stack_none:{st.stmt_id}"))
    syn_site = StmtId(-300_000 - abs(int(st.stmt_id)))
    out.append(InclusionConstraint(ConstraintKind.BASE_FACT, syn_site, unit.scope_id, None, none_s, ProductLatticeVal.from_exact_atom(ids.NONE_ATOM_ID)))
    out.append(InclusionConstraint(ConstraintKind.CALL, ex_site, unit.scope_id, ex_c, None, pos_arg_slots=((none_s, False),) * 3))


def _emit_forwarded_cb(
    unit: ir.IRScopeUnit, st: ir.IRCallStmt, offset: int, anc: ids.SlotId | None,
    idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    if len(st.pos_args) <= offset or st.pos_args[offset][1]:
        return
    slot = lambda v: hook_var_slot(unit, v, idx)
    pos = tuple((slot(n), s) for n, s in st.pos_args[offset + 1 :])
    kw = tuple((k, slot(n)) for k, n in st.kw_args) if offset == 0 else ()
    out.append(InclusionConstraint(ConstraintKind.CALL, st.stmt_id, unit.scope_id, slot(st.pos_args[offset][0]), anc, anchor_slot=anc, pos_arg_slots=pos, kw_arg_slots=kw))


def _emit_method_combinator(
    unit: ir.IRScopeUnit, st: ir.IRCallStmt, ld: tuple[str, str],
    aliases: Mapping[str, str], ctx_copied: set[str], exit_stacks: set[str],
    ex_site: StmtId, anc: ids.SlotId | None, idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    base_root = aliases.get(ld[0], ld[0])
    if ld[1] == "run" and base_root in ctx_copied:
        _emit_forwarded_cb(unit, st, 0, anc, idx, out)
    elif ld[1] == "run_in_executor":
        _emit_forwarded_cb(unit, st, 1, anc, idx, out)
    elif ld[1] == "add_done_callback" and st.pos_args and not st.pos_args[0][1]:
        fn_s, rx_s = hook_var_slot(unit, st.pos_args[0][0], idx), hook_var_slot(unit, ld[0], idx)
        out.append(InclusionConstraint(ConstraintKind.CALL, st.stmt_id, unit.scope_id, fn_s, None, pos_arg_slots=((rx_s, False),)))
    elif ld[1] in ("enter_context", "enter_async_context") and base_root in exit_stacks and len(st.pos_args) == 1:
        cm_s = hook_var_slot(unit, st.pos_args[0][0], idx)
        _emit_exit_stack_enter(unit, st, ld[1] == "enter_async_context", cm_s, anc, ex_site, idx, out)


def _record_special_local(
    unit: ir.IRScopeUnit, st: ir.IRCallStmt, tag: str | None,
    vars_objs: dict[str, str], ctx_copied: set[str], exit_stacks: set[str],
) -> bool:
    if st.target is None:
        return False
    if st.func_var == "vars" and "vars" not in unit.local_vars and len(st.pos_args) == 1:
        vars_objs[st.target] = st.pos_args[0][0]
        return True
    if tag == "contextvars.copy_context":
        ctx_copied.add(st.target)
        return True
    if tag in ("contextlib.ExitStack", "contextlib.AsyncExitStack"):
        exit_stacks.add(st.target)
        return True
    return False


def _step_async_call_stmt(
    unit: ir.IRScopeUnit, st: ir.IRCallStmt, aliases: Mapping[str, str],
    loads: Mapping[str, tuple[str, str]], strs: Mapping[str, str],
    vars_objs: dict[str, str], ctx_copied: set[str], exit_stacks: set[str],
    ex_site: StmtId, idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    tag = resolve_hook_tag(unit, st.func_var, aliases, loads, idx)
    if _record_special_local(unit, st, tag, vars_objs, ctx_copied, exit_stacks):
        return
    anc = idx.intern.intern_slot(ids.make_anchor_slot_desc(st.stmt_id)) if st.target is not None else None
    slot = lambda v: hook_var_slot(unit, v, idx)
    ld = loads.get(aliases.get(st.func_var, st.func_var))
    if _emit_object_dunder_bridge(unit, st, ld, strs, anc, slot, out):
        return
    if _emit_acm_invocation(unit, st, tag, anc, slot, idx, out):
        return
    if tag == "asyncio.to_thread":
        _emit_forwarded_cb(unit, st, 0, anc, idx, out)
    elif ld is not None:
        _emit_method_combinator(unit, st, ld, aliases, ctx_copied, exit_stacks, ex_site, anc, idx, out)


def _emit_vars_subscr_store(
    unit: ir.IRScopeUnit, st: ir.IRStoreSubscr, aliases: Mapping[str, str],
    strs: Mapping[str, str], vars_objs: Mapping[str, str], idx: HookIndex, out: list[InclusionConstraint],
) -> None:
    obj_v = vars_objs.get(aliases.get(st.base_var, st.base_var))
    kstr = strs.get(st.index_var)
    if obj_v is not None and kstr is not None:
        out.append(InclusionConstraint(ConstraintKind.STORE_ATTR, st.stmt_id, unit.scope_id, hook_var_slot(unit, st.value_var, idx), hook_var_slot(unit, obj_v, idx), member_name=kstr))


def emit_async_and_reflection_bridges(
    unit: ir.IRScopeUnit, idx: HookIndex, out: list[InclusionConstraint]
) -> None:
    """Emit Stage-1 bridges for object dunders, vars(), @asynccontextmanager, ExitStack, and asyncio."""
    aliases, strs = hook_copy_aliases(unit), hook_const_strs(unit)
    loads = {s.target: (s.base_var, s.attr_name) for s in unit.stmts if isinstance(s, ir.IRLoadAttr)}
    vars_objs: dict[str, str] = {}
    ctx_copied, exit_stacks = set[str](), set[str]()
    with_exits = [s for s in unit.stmts if isinstance(s, ops.IRWithExit)]
    for st in unit.stmts:
        if isinstance(st, ops.IRWithEnter):
            if st.as_target and aliases.get(st.ctx_var, st.ctx_var) in exit_stacks:
                exit_stacks.add(st.as_target)
        elif isinstance(st, ir.IRStoreSubscr):
            _emit_vars_subscr_store(unit, st, aliases, strs, vars_objs, idx, out)
        elif isinstance(st, ir.IRCallStmt):
            ex_site = with_exits[-1].stmt_id if with_exits else st.stmt_id
            _step_async_call_stmt(unit, st, aliases, loads, strs, vars_objs, ctx_copied, exit_stacks, ex_site, idx, out)
