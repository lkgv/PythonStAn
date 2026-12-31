"""Recover a requested function from its real decorator stage for V_H only."""
from __future__ import annotations

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.proof_calls_v31 import compatible
from pythonstan.tcb_core.gates.recent_object_v31 import Refused, require
from pythonstan.tcb_core.global_base.constraints_decorators import decorator_stage
from pythonstan.tcb_core.lattice import intern_table as ids


def _unique(methods, qualname):
    bindings = methods.functions.get(qualname, ())
    require(len(bindings) == 1)
    return bindings[0]


def _singleton(methods, desc):
    v = methods.values.get(desc)
    require(v and v.is_closed_exact() and len(v.v_exact) == 1)
    index = ids.AtomId(next(iter(v.v_exact)))
    atom = methods.intern.get_atom(index)
    require(atom.kind is ids.AtomKind.FUNCTION)
    return index, atom.qualname


def _argument_return(fn):
    require(fn.kind is ir.ScopeKind.FUNCTION and fn.param_sig is not None)
    sig = fn.param_sig
    args = sig.posonly_params + sig.pos_or_kw_params
    require(len(args) == 1 and not sig.kwonly_params and not sig.kwarg_name and not sig.vararg_name)
    first, = args
    require(first not in fn.cell_vars and first not in fn.free_vars)
    require(all(first not in ir.stmt_write_vars(s) for s in fn.stmts))
    returns = [st for st in fn.stmts if isinstance(st, ir.IRReturnStmt)]
    require(len(returns) == 1 and returns[0].value_var == first and returns[0] is fn.stmts[-1])
    require(not any(isinstance(st, (ir.IRJumpCond, ir.IRGoto)) for st in fn.stmts))


def _definition(methods, name):
    fn = _unique(methods, name)
    require(fn.kind is ir.ScopeKind.FUNCTION and fn.parent_scope_id is not None)
    owner = methods.by_id.get(fn.parent_scope_id)
    require(owner and owner.kind is ir.ScopeKind.MODULE)
    key = name.rsplit(".", 1)[-1]
    require(name == owner.qualname + "." + key and key.isidentifier())
    bindings = [st for st in owner.stmts if key in ir.stmt_write_vars(st)]
    require(len(bindings) == 2)
    decl, apply = bindings
    require(isinstance(decl, ir.IRFuncDef) and decl.child_scope_id == fn.scope_id)
    require(isinstance(apply, ir.IRCallStmt) and decl.decorator_vars == (apply.func_var,))
    require(apply.pos_args == ((key, False),) and not apply.kw_args)
    require(not decl.is_async and not decl.is_generator and not decl.is_coroutine)
    return fn, owner, key, decl, apply


def _witness(methods, slot, name, solver):
    value = methods.values.get(slot)
    require(value and value.omega_open and slot.owner_id in methods.calls)
    host, call = methods.calls[slot.owner_id]
    require(call.stmt_id >= 0 and call.stmt_id not in host.compiler_only_dispatch_ids)
    fn, mod, key, decl, apply = _definition(methods, name)
    require(compatible(fn.param_sig, call, False))
    step = ids.make_var_slot_desc(mod.scope_id, decorator_stage(decl.stmt_id, 0))
    ident, original = _singleton(methods, step)
    require(original == name)
    _, invoked = _singleton(methods, ids.make_call_target_slot_desc(apply.stmt_id))
    fn_decorator = _unique(methods, invoked)
    require(fn_decorator.scope_id not in solver._suspending)
    require(any(e.provenance == "Exact" and e.callee_qualname == invoked
                for e in solver._calls_by_stmt.get(apply.stmt_id, ())))
    _argument_return(fn_decorator)
    module_value = methods.values.get(ids.make_var_slot_desc(mod.scope_id, key))
    require(module_value and not module_value.v_heur and module_value.v_exact.contains(ident))
    return ident


def proposed_function(methods, desc, slot, solver):
    """The untrusted alias must already resolve as an ordinary global variable."""
    if desc.kind is not ids.AtomKind.INSTANCE or desc.alloc_stmt_id is not None or desc.class_qualname:
        return None
    if slot.kind is not ids.SlotKind.CALL_TARGET_ANCHOR or slot.version_tag:
        return None
    try:
        return _witness(methods, slot, desc.qualname, solver)
    except Refused:
        return None
