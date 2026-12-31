"""R10 safety refinement. Incomplete negative evidence permits only a downgrade to unknown."""

from __future__ import annotations

from collections import defaultdict, deque

from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.tcb_core import ir_nodes as ir

# Python can enter these through a protocol even when the IR has no call with that spelling.
PROTOCOLS = frozenset(
    """__str__ __bytes__ __format__ __repr__ __len__ __length_hint__ __reversed__
__contains__ __iter__ __next__ __getstate__ __setstate__ __reduce__ __reduce_ex__ __getnewargs__
__getnewargs_ex__ __copy__ __deepcopy__ __iadd__ __isub__ __imul__ __imatmul__ __itruediv__
__ifloordiv__ __imod__ __ipow__ __ilshift__ __irshift__ __iand__ __ixor__ __ior__ __index__
__float__ __int__ __round__ __complex__ __hash__ __lt__ __le__ __ne__ __gt__ __ge__ __del__
__instancecheck__ __subclasscheck__ __class_getitem__ __await__ __missing__ __fspath__""".split()
)


def _names(scopes):
    named = set()
    selected = set()
    for unit in scopes:
        for st in unit.stmts:
            if isinstance(st, ir.IRLoadAttr):
                selected.add(st.attr_name)
            if isinstance(st, ir.IRAssignConst) and type(st.lit_val) is str:
                selected.add(st.lit_val)
            if not isinstance(st, (ir.IRFuncDef, ir.IRClassDef)):
                named.update(ir.stmt_read_vars(st))
    return named, selected


def initial_hazards(units, owners, universe):
    """Use all statically loaded code. Unresolved names can also escape from nested scopes."""
    named, selected = _names(units)
    referenced = named | selected
    hazards = {}
    for q in sorted(universe):
        name = q.rsplit(".", 1)[-1]
        cls = owners.get(q)
        if cls and name in PROTOCOLS:
            hazards[q] = "implicit Python protocol"
        elif not cls and name in named:
            hazards[q] = "function value read"
        elif cls and name in selected and cls.rsplit(".", 1)[-1] in referenced:
            hazards[q] = "alternative receiver has a referenced method"
    return hazards


def withdraw(universe, hazards, epairs, structural, companions):
    """Close over all consequences including intermediates outside the scored universe."""
    outgoing = defaultdict(set)
    for group in (epairs, structural):
        for u, v in group:
            outgoing[u].add(v)
    for cls, methods in companions.items():
        outgoing[cls].update(methods)
    why = dict(hazards)
    todo = deque(sorted(why))
    while todo:
        src = todo.popleft()
        for dst in sorted(outgoing.get(src, ())):
            if dst not in why:
                why[dst] = "possible predecessor " + src
                todo.append(dst)
    return {q: why[q] for q in sorted(universe) if q in why}


def external_callers(output) -> frozenset[str]:
    """No synthetic entry is published for a possibly callable library member."""
    scopes = getattr(getattr(output, "pt_solver", None), "open_library_scopes", ())
    return frozenset(canonical_call_pair("", output.sym_index.get_scope_unit(uid).qualname)[1]
                     for uid in scopes)


def uncertain_targets(output, facts, epairs, negative):
    if not negative:
        return {}
    sym = output.sym_index
    units = (sym.get_scope_unit(sid) for sid in sym.scope_ids_in_project())
    hazard = initial_hazards(units, facts.func_owner_cls, facts.func_owner_cls)
    return withdraw(negative, hazard, epairs, facts.structural_edges, facts.cls_companions)
