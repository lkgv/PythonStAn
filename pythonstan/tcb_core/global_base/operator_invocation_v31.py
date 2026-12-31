"""Positive native dispatch for operator.methodcaller('ordinary_method')(object).

No supplied name, inferred owner or closed result. The source must authenticate
an immediate factory application. Each proposed receiver must already occur
in the ordinary argument and at its own native class-construction site.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.lattice.intern_table import (
    AtomDescriptor, AtomId, AtomKind, make_anchor_slot_desc, make_call_target_slot_desc,
)

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.constraint_builder import InclusionConstraint
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver

_FACTORY = AtomDescriptor(AtomKind.BUILTIN_FUNC, "operator.methodcaller")


@dataclass(frozen=True, slots=True)
class Site:
    factory: StmtId
    label: str
    requires_receipt: bool = False


def _matches(op, call):
    if not isinstance(op, ir.IRCallStmt) or not isinstance(call, ir.IRCallStmt):
        return False
    if op.kw_args or call.kw_args or not op.target or not op.target.startswith("$"):
        return False
    return op.target == call.func_var and op.span.start_line == call.span.start_line


def _site(names, text, op, call):
    if not _matches(op, call) or op.func_var not in names:
        return None
    if not isinstance(text, ir.IRAssignConst) or not text.target.startswith("$"):
        return None
    if op.pos_args != ((text.target, False),) or not isinstance(text.lit_val, str):
        return None
    if not text.lit_val.isidentifier() or text.lit_val.startswith("__"):
        return None
    return Site(op.stmt_id, text.lit_val)


def _imports(scope):
    eligible, excluded = set(), set()
    for st in scope.stmts:
        if (isinstance(st, ir.IRImportStmt) and st.module_qualname == "operator"
                and st.imported_symbol == "methodcaller" and not st.relative_level):
            if st.target_var in eligible:
                excluded.add(st.target_var)
            eligible.add(st.target_var)
        else:
            excluded.update(ir.stmt_write_vars(st))
        if isinstance(st, ir.IRImportStmt) and st.imported_symbol == "*":
            return set()
    return eligible - excluded


def _computed(scope, names):
    """Defer non-adjacent calls to the finite proof, including the evaluated argument."""
    stmts = scope.stmts
    calls = {st.func_var: st for st in stmts if isinstance(st, ir.IRCallStmt)}
    for text, op in zip(stmts, stmts[1:]):
        if not isinstance(op, ir.IRCallStmt) or not op.target:
            continue
        call = calls.get(op.target)
        if call is None or call.stmt_id <= op.stmt_id:
            continue
        if site := _site(names, text, op, call):
            yield call.stmt_id, replace(site, requires_receipt=True)


def sites(s: IncrementalPointsToSolver) -> dict[StmtId, Site]:
    if not s._options.literal_methodcaller or "operator" in s._sym_index.all_module_qualnames():
        return {}
    imports = {u.module_qualname: _imports(u) for u in s._scopes.values()
               if u.kind is ir.ScopeKind.MODULE}
    result = {}
    for scope in s._scopes.values():
        if scope.kind is not ir.ScopeKind.FUNCTION:
            continue
        names = imports.get(scope.module_qualname, set()) & scope.global_vars
        if not names:
            continue
        stmts = scope.stmts
        if s._plan is not None and s._plan.finite_root:
            result.update(_computed(scope, names))
        for text, op, invoke in zip(stmts, stmts[1:], stmts[2:]):
            if plan := _site(names, text, op, invoke):
                result[invoke.stmt_id] = plan
    return result


def _plain(s, name, label):
    definitions = s._class_defs.get(name, ())
    if len(definitions) != 1:
        return None
    cls, = definitions
    if cls.base_vars or cls.metaclass_var or cls.decorator_vars or cls.keyword_vars:
        return None
    unit = s._scopes[cls.child_scope_id]
    if s._mro_module_tampered(unit.module_qualname):
        return None
    blocked = {"__getattribute__", "__getattr__", "__new__"}
    if blocked & s._descriptors.writes.get(name, set()):
        return None
    member = s._descriptors.direct(name, label)
    if member is None or member.binding != "method" or member.target.qualname != name + "." + label:
        return None
    return member.target


def _receiver(s, owner):
    obj = s._intern.get_atom(owner)
    birth = obj.alloc_stmt_id
    if obj.kind is not AtomKind.INSTANCE or birth is None or not obj.class_qualname:
        return None
    project = s._statement_scopes.get(birth)
    if project in s._frames.scopes or (project, birth) not in s._explicit_calls:
        return None
    callee = s._intern._slot_map.get(make_call_target_slot_desc(birth))
    value = s._intern._slot_map.get(make_anchor_slot_desc(birth))
    if callee is None or value is None or not s._slot(value).v_exact.contains(owner):
        return None
    cls = AtomDescriptor(AtomKind.CLASS, obj.class_qualname)
    if not any(s._intern.get_atom(AtomId(a)) == cls for a in s._slot(callee).v_exact):
        return None
    return obj.class_qualname, callee, value


def _invoke(s, item, owner, label, inputs, final):
    proof = _receiver(s, owner)
    if proof is None:
        return
    cls, callee, value = proof
    target = _plain(s, cls, label)
    if target is None:
        return
    if (target.scope_id in s._frames.scopes or item.scope_id in s._frames.scopes
            or s._operator_sites[item.stmt_id].requires_receipt):
        proved = s.contracts.matched_operator(s, item.src_slot, item.stmt_id, inputs[1], owner)
        if proved != target.qualname:
            return
    deps = (*inputs, callee, value)
    call = replace(item, pos_arg_slots=())
    transfer = s._dispatch_function(call, target, owner, final=final, exact=True, producers=deps)
    if transfer.no_normal_flow:
        return
    s._record_call(call, target.qualname, True)
    s._implicit_targets.add(target.scope_id)
    result = transfer.value.join(s._open(item.stmt_id), s._norm)
    s._derive(item.dst_slot, result, item.src_slot, *deps, *transfer.producers)


def dispatch(s: IncrementalPointsToSolver, item: InclusionConstraint, plan: Site, final: bool) -> None:
    if item.synthetic_entry or s._frames.conditional(item):
        return
    if item.scope_id in s._frames.scopes and item.src_slot not in s.contracts.by_call:
        return
    if s._class_namespace_reflection or {plan.label, None, "__class__", "methodcaller"} & s._attribute_writes:
        return
    factory = s._intern._slot_map.get(make_call_target_slot_desc(plan.factory))
    if factory is None:
        return
    factory = s._frames.version(factory, int(item.provenance_bit))
    if not s._sole_canonical_builtin(factory, _FACTORY):
        return
    if s._mro_module_tampered(s._scopes[item.scope_id].module_qualname):
        return
    match item.pos_arg_slots:
        case [(actual, False)] if not item.kw_arg_slots:
            for atom in s._slot(actual).v_exact:
                _invoke(s, item, AtomId(atom), plan.label, (factory, actual), final)
