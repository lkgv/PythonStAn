"""One provenance bit per callee for guarded entry queries on a settled publication.

The fallback is the original, unfiltered parameter state. Only a proved invocation
can use the second state. No value flows back into the native solver. In particular
this does not prove heap contents, body effects, reachability, or normal termination.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from pythonstan.clients_and_eval.type_inference_client import _param_names
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    BoundArgument,
    CallArguments,
    CallBindProcessor,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value, lattice_leq
from pythonstan.tcb_core.orchestrator import SessionOutput


@dataclass(frozen=True, slots=True)
class Incoming:
    caller: str
    statement: int
    reason: str


@dataclass(frozen=True, slots=True)
class EntryContexts:
    """Two abstract input states, even for a function with many call sites."""

    body: str
    closed_sites: tuple[Incoming, ...]
    other_sites: tuple[Incoming, ...]
    incomplete_callers: bool
    baseline: tuple[tuple[str, Value], ...]
    pure: tuple[tuple[str, Value], ...]

    def inputs(self, caller: str, statement: int):
        """A missing, ambiguous or unmatched caller always gets the coarse open view."""
        if type(statement) is int and Incoming(caller, statement, "pure") in self.closed_sites:
            return self.pure, False
        return self.baseline, True


def _pure(value: Value):
    # Require V_H itself empty. Even redundant heuristic support is deliberately refused.
    return bool(value.v_exact) and not value.v_heur and not value.omega_open


def _simple(call):
    return (
        call.generator_body is None
        and call.subscript_delete is None
        and not any(star for _, star in call.pos_args)
        and all(k is not None for k, _ in call.kw_args)
    )


def _allowed(fn, definition):
    if not definition or not fn.param_sig or fn.is_comprehension or fn.cell_vars:
        return False
    sig = fn.param_sig
    captures = sig.vararg_name or sig.kwarg_name
    deferred = definition.is_async or definition.is_generator or definition.is_coroutine
    return (
        not captures and not deferred and not definition.decorator_vars and bool(_param_names(fn))
    )


def _combine(values):
    mask = Value.bottom().v_exact
    for v in values:
        if not _pure(v):
            raise ValueError("open evidence cannot enter the pure context")
        mask = mask.union(v.v_exact)
    return Value(v_exact=mask)


class _Inputs:
    """Index existing, unversioned slots. Do not intern missing evidence."""

    def __init__(self, out):
        self.out = out
        self.solver = out.pt_solver
        self.slots = {}
        for i in map(ids.SlotId, range(out.intern.slot_count())):
            desc = out.intern.get_slot(i)
            if not desc.version_tag and desc.kind in {
                ids.SlotKind.PARAM,
                ids.SlotKind.VAR,
                ids.SlotKind.CALL_TARGET_ANCHOR,
            }:
                self.slots[desc] = i
        self.writers = defaultdict(list)
        self.definitions = {}
        self.by_name = defaultdict(list)
        self.sites = {}
        self.edges = defaultdict(list)
        for sid in out.sym_index.scope_ids_in_project():
            self.index(out.sym_index.get_scope_unit(sid))
        for site, edge in self.solver.call_edges_by_statement():
            self.edges[site].append(edge)

    def index(self, scope):
        self.by_name[scope.qualname].append(scope)
        for st in scope.stmts:
            if isinstance(st, ir.IRCallStmt):
                self.sites[st.stmt_id] = scope, st
            if isinstance(st, ir.IRFuncDef):
                self.definitions[st.child_scope_id] = st
            for name in ir.stmt_write_vars(st):
                self.writers[scope.scope_id, name].append(st)

    def read(self, desc):
        slot = self.slots.get(desc)
        return self.solver.get_slot_val(slot) if slot is not None else Value.bottom()

    def var(self, scope, name):
        if name in scope.global_vars or name in scope.free_vars or name in scope.cell_vars:
            return Value.bottom()
        kind = ids.SlotKind.PARAM if name in _param_names(scope) else ids.SlotKind.VAR
        return self.read(ids.SlotDescriptor(kind, scope.scope_id, name))

    def local(self, caller, name, before):
        """A unique local literal or allocation may bypass an incomplete caller set."""
        while True:
            if (
                name in _param_names(caller)
                or name in caller.global_vars
                or name in caller.free_vars
                or name in caller.cell_vars
            ):
                return False
            writers = self.writers.get((caller.scope_id, name), ())
            if len(writers) != 1 or writers[0].stmt_id >= before:
                return False
            st = writers[0]
            if not isinstance(st, ir.IRCopyVar):
                return isinstance(st, (ir.IRAssignConst, ir.IRAllocObj))
            if st.may_read_unbound:
                return False
            name, before = st.source, st.stmt_id

    def argument(self, caller, name, site):
        if not self.local(caller, name, site) and not self.solver.is_all_callers_closed(
            caller.scope_id
        ):
            return BoundArgument(Value.bottom())
        return BoundArgument(self.var(caller, name))

    def plan(self, caller, call, fn, receiver):
        def arg(name):
            return self.argument(caller, name, call.stmt_id)

        supplied = CallArguments(
            tuple(arg(n) for n, _ in call.pos_args),
            tuple((k, arg(n)) for k, n in call.kw_args),
        )
        # An omitted default requires separate definition-time evidence and is refused.
        return CallBindProcessor().bind_call_arguments(
            fn.param_sig, supplied, {}, bound_self=receiver
        )

    def target(self, site, fn):
        anchor = self.read(ids.make_call_target_slot_desc(site))
        if not _pure(anchor) or len(anchor.v_exact) != 1:
            return "anchor", None
        (a,) = anchor.v_exact
        atom = self.out.intern.get_atom(ids.AtomId(a))
        if atom.qualname != fn.qualname:
            return "body", None
        if atom.kind is ids.AtomKind.FUNCTION:
            return "", None
        ref = atom.receiver_atom
        if atom.kind is not ids.AtomKind.BOUND_METHOD or ref is None:
            return "descriptor", None
        if self.out.intern.get_atom(ref).kind is not ids.AtomKind.INSTANCE:
            return "receiver", None
        return "", BoundArgument(Value.from_exact_atom(ref))

    def eligible(self, caller, call):
        site = call.stmt_id
        edges = self.edges[site]
        if len(edges) != 1 or edges[0].provenance != "Exact":
            return "dispatch"
        ev = self.solver.call_site_evidence(caller.scope_id, site)
        if not ev.callee_closed or ev.opaque_effect or ev.binding_errors:
            return "evidence"
        return "" if _simple(call) else "unpacking"

    def bind(self, caller, call, fn):
        if reason := self.eligible(caller, call):
            return reason, ()
        bad, receiver = self.target(call.stmt_id, fn)
        if bad:
            return bad, ()
        plan = self.plan(caller, call, fn, receiver)
        if not isinstance(plan, BindingPlan) or plan.varargs or plan.kwargs:
            return "binding", ()
        values = tuple((n, a.value) for n, a in plan.named)
        if not values or not all(_pure(v) for _, v in values):
            return "operand", ()
        if not all(lattice_leq(v, self.var(fn, n), self.out.intern) for n, v in values):
            return "coverage", ()
        return "pure", values

    def split(self, fn, callers):
        closed, other = [], []
        values = defaultdict(list)
        baseline = tuple((n, self.var(fn, n)) for n in _param_names(fn))
        for caller, call in callers:
            reason, row = self.bind(caller, call, fn)
            route = Incoming(caller.qualname, int(call.stmt_id), reason)
            if reason == "pure" and {n for n, _ in row} == set(_param_names(fn)):
                closed.append(route)
                for n, v in row:
                    values[n].append(v)
            else:
                other.append(route)
        pure = tuple((n, _combine(values[n])) for n, _ in baseline if values[n])
        return EntryContexts(
            fn.qualname,
            tuple(closed),
            tuple(other),
            not self.solver.is_all_callers_closed(fn.scope_id),
            baseline,
            pure,
        )

    def views(self):
        incoming = defaultdict(list)
        for site, edges in sorted(self.edges.items()):
            if site not in self.sites:
                continue
            for name in sorted({e.callee_qualname for e in edges}):
                incoming[name].append(self.sites[site])
        result = []
        for name, sites in sorted(incoming.items()):
            candidates = self.by_name[name]
            if len(candidates) == 1:
                fn = candidates[0]
                if _allowed(fn, self.definitions.get(fn.scope_id)):
                    result.append(self.split(fn, sites))
        return tuple(result)


def _read(out):
    epoch = out.tamper_indexer.current_epoch()
    if (
        out.pt_solver._budget_exhausted
        or epoch != out._publication.tamper_epoch
        or out.syntax_residuals
    ):
        return ()
    result = _Inputs(out).views()
    if epoch != out.tamper_indexer.current_epoch():
        return ()
    return result


def entry_contexts(out: SessionOutput) -> tuple[EntryContexts, ...]:
    """Recompute within the current publication. Results are snapshot-local observations."""
    return out.read_current(_read)
