"""Encode trusted branch, calling-convention, and heap-version feasibility."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from operator import ge, gt, le, lt
from time import perf_counter_ns
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, NamedTuple, TypeAlias, cast

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import ir_nodes as ir, protocols as pr, telemetry as tm
from pythonstan.tcb_core.lattice import intern_table as ids, product_lattice as pl
from pythonstan.tcb_core.local_refine import local_state as ls, meta_descriptor_ops as mdo
from pythonstan.tcb_core.smt_seal import (
    hop_heap_causality as hhc,
    qf_ufidl_native as nat,
    qf_ufidl_z3 as z3b,
    safety_exemptions as se,
)

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine import interproc_slice_runner as isr

CallChainHop, encode_pep570_binding = hhc.CallChainHop, hhc.encode_pep570_binding
encode_heap_version_causality = hhc.encode_heap_version_causality
check_predicate_safety_exemption = se.check_predicate_safety_exemption
PREDICATE_SAFETY_HOOKS: Final = se._TYPE_HOOKS | se._COMPARISON_HOOKS
_AK, _GK, _BOTTOM = ids.AtomKind, cfg.GuardPredKind, pl.ProductLatticeVal.bottom()
_Aid: TypeAlias = ids.AtomId
_Val: TypeAlias = pl.ProductLatticeVal
_Vals: TypeAlias = Sequence[_Val]
_State: TypeAlias = ls.LocalExecState
_StOpt: TypeAlias = _State | None
_Intern: TypeAlias = ids.SessionInternTable
_Jump: TypeAlias = ir.IRJumpCond
_Form: TypeAlias = pr.QFUFIDLFormula
_FOpt: TypeAlias = _Form | None
_FSet: TypeAlias = frozenset[str]
_Hks: TypeAlias = tuple[_FSet, _FSet]
_Out: TypeAlias = list[tuple[str, bool]] | None
_Hist: TypeAlias = Iterator[cfg.EdgeGuardSpec]
_B, _I, _S, _Y, _N = _AK.CONST_BOOL, _AK.CONST_INT, _AK.CONST_STR, _AK.CONST_BYTES, _AK.CONST_NONE
_C = _AK.CLASS
_CONCRETE_KINDS: Final = frozenset((_B, _I, _S, _Y, _N))
_BT1 = ((_N, "NoneType"), (_B, "bool"), (_I, "int"), (_AK.INT_TOP, "int"))
_BT2 = ((_S, "str"), (_AK.STR_TOP, "str"), (_Y, "bytes"))
_BUILTIN_TYPES: Final[Mapping[ids.AtomKind, str]] = MappingProxyType(
    {k: f"builtins.{v}" for k, v in (*_BT1, *_BT2)}
)
_EXTRA_B: Final = ("builtins.list", "builtins.tuple", "builtins.dict", "builtins.set")
_SEALED_BUILTINS: Final = frozenset((*_BUILTIN_TYPES.values(), *_EXTRA_B))
_FINAL_BUILTINS: Final = frozenset(("builtins.NoneType", "builtins.bool", "builtins.slice"))
_META_KINDS: Final = frozenset((_C, _AK.FUNCTION, _AK.MODULE, _AK.BOUND_METHOD, _AK.BUILTIN_FUNC))
_TYPE_KINDS: Final = frozenset(("isinstance", "issubclass", "type_is", "type_is_not"))
_INT_RELS: Final = MappingProxyType({"lt": lt, "le": le, "lte": le, "gt": gt, "ge": ge, "gte": ge})
_HOOK_OPS: Final = frozenset(("truth", "bool", "not", "eq", "ne", "noteq", "eq_const", *_INT_RELS))
_BranchPrefix: TypeAlias = Callable[
    [_Jump, bool, cfg.EdgeGuardSpec | None], tuple[bool, cfg.EdgeGuardSpec | None]
]
_GuardFrame: TypeAlias = tuple[cfg.ScopeId, _BranchPrefix]
_NATIVE_INTS: Final = frozenset((_I, _AK.INT_TOP))
_NEGATE_ORDER: Final = MappingProxyType({"<": ">=", "<=": ">", ">": "<=", ">=": "<"})
_KEEP: Final = (nat.NativeQFUFIDLSolver, z3b._RecordingBackend, z3b._ReplayBackend)


def _operand_vals(jump: _Jump, st: _State) -> tuple[_Val, ...]:
    out: list[_Val] = []
    for name in jump.pred_operands or (jump.cond_var,):
        matches = tuple(v for (_, key), v in st.env_map.items() if key == name)
        if len(matches) != 1:
            return ()
        out.append(matches[0])
    return tuple(out)


def _closed_singletons(values: _Vals) -> tuple[_Aid, ...]:
    if any(not v.is_closed_exact() or len(v.v_exact) != 1 for v in values):
        return ()
    return tuple(_Aid(next(iter(v.v_exact))) for v in values)


def _predicate_truth(op: str, aids: tuple[_Aid, ...], intern: _Intern) -> bool | None:
    if op in {"is", "is_not"} and len(aids) == 2:
        return (aids[0] == aids[1]) == (op == "is")
    atoms = tuple(intern.get_atom(aid) for aid in aids)
    if any(a.kind not in _CONCRETE_KINDS for a in atoms):
        return None
    if len(atoms) == 1 and op in {"not", "truth", "bool"}:
        return bool(atoms[0].const_val) != (op == "not")
    return _binary_truth(op, atoms[0].const_val, atoms[1].const_val) if len(atoms) == 2 else None


def _binary_truth(op: str, lhs: Any, rhs: Any) -> bool | None:
    if op in {"eq", "ne", "noteq", "eq_const"}:
        return bool(lhs == rhs) == (op in {"eq", "eq_const"})
    rel = _INT_RELS.get(op)
    seq = (type(lhs) is str and type(rhs) is str) or (type(lhs) is bytes and type(rhs) is bytes)
    if rel is not None and ((isinstance(lhs, int) and isinstance(rhs, int)) or seq):
        return bool(rel(lhs, rhs))
    return None


def _history(jmp: _Jump, gd: cfg.EdgeGuardSpec, st: _State, prove: _BranchPrefix) -> _Hist:
    pred = gd.subject_var, gd.pred_kind
    for e in reversed(st.path_guards):
        if not isinstance(e, cfg.EdgeGuardSpec):
            break
        if (e.subject_var, e.pred_kind) == pred and prove(jmp, gd.polarity, e) == (True, gd):
            yield e


class DeferredBranchState(NamedTuple):
    read: Callable[[], _State]


@dataclass(frozen=True, slots=True)
class _TimedPruner:
    encoder: MultiHopFeasibilityEncoder
    metrics: tm.TelemetrySink
    timeout_ms: int
    frame: _GuardFrame | None = None

    def bind_guard_scope(self, g: cfg.ControlFlowGraph, p: _BranchPrefix) -> _TimedPruner:
        return replace(self, frame=(g.scope_id, p))

    def __call__(self, jump: _Jump, side: bool, state: _State | DeferredBranchState) -> bool:
        t0 = perf_counter_ns()
        rej = self.encoder.is_branch_prunable(
            jump, side, state, timeout_ms=self.timeout_ms, frame=self.frame
        )
        cnt = (("smt_branches_pruned", int(rej)),)
        tm.emit_metric_safe(self.metrics, "Stage2_SMT", "branch_check", t0, cnt)
        return rej


def _boolean_path(term: str, pol: bool, facts: tuple[pr.EqLiteral, ...]) -> _Form:
    return pr.QFUFIDLFormula(
        (), (*facts, pr.EqLiteral(term, str(pol), True), pr.EqLiteral("True", "False", False))
    )


def _integer_path(
    t: str, sc: cfg.ScopeId, st: _State, it: _Intern, cur: cfg.EdgeGuardSpec, h: _Hist
) -> _FOpt:
    def encode(g: cfg.EdgeGuardSpec) -> pr.DiffConstraint | None:
        opp = _NEGATE_ORDER.get(g.cmp_op)
        if opp is None or g.rhs_var is None:
            return None
        atoms = _closed_singletons((cast(_Val, st.env_map.get((sc, g.rhs_var), _BOTTOM)),))
        lit = it.get_atom(atoms[0]) if atoms else None
        if lit is None or lit.kind is not _I or type(lit.const_val) is not int:
            return None
        op, bnd = g.cmp_op if g.polarity else opp, lit.const_val
        if op in {"<", "<="}:
            return pr.DiffConstraint(t, "integer:zero", bnd - int(op == "<"))
        return pr.DiffConstraint("integer:zero", t, -bnd - int(op == ">"))

    bound, diffs = encode(cur), tuple(filter(None, map(encode, h)))
    return pr.QFUFIDLFormula((*diffs, bound), ()) if diffs and bound is not None else None


def _mro_ok(cn: str, tgt: _Aid, tn: str, opn: bool, st: _StOpt, it: _Intern) -> bool | None:
    if tn == "builtins.object" or cn == tn:
        return True
    if cn in _SEALED_BUILTINS:
        return (cn, tn) == ("builtins.bool", "builtins.int")
    if tn in _FINAL_BUILTINS or st is None:
        return False if tn in _FINAL_BUILTINS else None
    mro = mdo._mro(it.intern_atom(ids.AtomDescriptor(_C, cn)), st, it)
    cl = mro.is_exact_closed and not opn
    return True if tgt in mro.mro_classes else (False if cl else None)


def _inst_cns(
    a: _Aid, d: ids.AtomDescriptor, b: str, st: _StOpt, it: _Intern
) -> tuple[tuple[str, ...], bool]:
    if not d.class_qualname:
        return (), False
    if d.kind is _AK.CLASS_REP or (d.alloc_stmt_id is not None and d.alloc_stmt_id < 0):
        return (() if b == "type_is" else (d.class_qualname,)), True
    if st is None or d.class_qualname in _SEALED_BUILTINS:
        return (d.class_qualname,), False
    bad = ls.FieldSlotKey(a, "any_key", "*"), ls.FieldSlotKey(a, "attr", "__class__")
    if bad[0] in st.heap_ver_map or bad[1] in st.heap_ver_map:
        return (), False
    live = st.live_class_map.get(a)
    cns = tuple(it.get_atom(_Aid(c)).qualname for c in live) if live else (d.class_qualname,)
    return cns, False


def _type_pair(k: str, a: _Aid, t: _Aid, st: _StOpt, it: _Intern) -> list[bool] | None:
    d, td = it.get_atom(a), it.get_atom(t)
    if td.kind is not _C:
        return None
    neg, base = k == "type_is_not", ("type_is" if k in {"type_is", "type_is_not"} else k)
    cns: tuple[str, ...]
    if base == "issubclass":
        cns, opn = ((d.qualname,), False) if d.kind is _C else ((), False)
    elif (b := _BUILTIN_TYPES.get(d.kind)) is not None:
        cns, opn = (b,), False
    elif d.kind in (_AK.INSTANCE, _AK.CLASS_REP):
        cns, opn = _inst_cns(a, d, base, st, it)
    else:
        return None
    out, tn = list[bool](), td.qualname
    for cn in cns:
        r = (cn == tn) if base == "type_is" else _mro_ok(cn, t, tn, opn, st, it)
        if r is None:
            return None
        out.append(r ^ neg)
    return out or None


def _domain_formula(var: str, pol: bool, outcomes: Sequence[tuple[str, bool]]) -> _Form:
    dom_t, hit = sorted({t for t, _ in outcomes}), sorted({t for t, ok in outcomes if ok == pol})
    syms = sorted({*dom_t, *(hit or ("tag:__empty__",))})
    neqs = tuple(pr.EqLiteral(a, b, False) for i, a in enumerate(syms) for b in syms[i + 1 :])
    dom = pr.DisjunctiveClause(tuple(((), (pr.EqLiteral(var, d, True),)) for d in dom_t))
    base = (pr.EqLiteral("True", "False", False), *neqs)
    if len(hit) <= 1:
        tgt = hit[0] if hit else "tag:__empty__"
        return pr.QFUFIDLFormula((), (*base, pr.EqLiteral(var, tgt, True)), (dom,))
    pol_c = pr.DisjunctiveClause(tuple(((), (pr.EqLiteral(var, m, True),)) for m in hit))
    return pr.QFUFIDLFormula((), base, (dom, pol_c))


def _norm_none(kind: str, vals: _Vals, it: _Intern) -> tuple[str, _Vals]:
    if len(vals) == 2 and kind in {"is", "is_not"}:
        s0, s1 = _closed_singletons(vals[:1]), _closed_singletons(vals[1:])
        n0 = bool(s0) and it.get_atom(s0[0]).kind is _N
        n1 = bool(s1) and it.get_atom(s1[0]).kind is _N
        if n1 or n0:
            return ("is_none" if kind == "is" else "is_not_none"), (vals[0] if n1 else vals[1],)
    return kind, vals


class MultiHopFeasibilityEncoder:
    def __init__(
        self,
        solver: pr.QFUFIDLSolverBackend,
        intern: _Intern,
        classes_for_hooks: Mapping[str, _FSet] | None = None,
    ) -> None:
        self._solver, self._intern = solver, intern
        self._native, self._elapsed_smt_ns = nat.NativeQFUFIDLSolver(), 0
        by_cls: dict[str, set[str]] = {}
        for name, classes in (classes_for_hooks or {}).items():
            for cls in classes:
                by_cls.setdefault(cls, set()).add(name)
        self._class_hooks = {cls: frozenset(names) for cls, names in by_cls.items()}

    def _solve(self, f: _Form, ms: int) -> pr.SolveStatus:
        t0, fused = perf_counter_ns(), self._elapsed_smt_ns >= 5_000_000_000
        comp = len(f.disjunctions) > 1 or any(
            bool(d) or len(e) > 1 for c in f.disjunctions for d, e in c.branches
        )
        if type(self._solver) is z3b.Z3QFUFIDLSolver:
            slv = self._solver if (not fused and comp) else self._native
            st = slv.solve(f, min(ms, 30) if slv is self._solver else ms)
        elif fused and not hasattr(self._solver, "calls") and type(self._solver) not in _KEEP:
            st = self._native.solve(f, ms)
        else:
            st = self._solver.solve(f, ms)
        self._elapsed_smt_ns += max(0, perf_counter_ns() - t0)
        return st

    def _hooks_for(self, values: _Vals) -> _FSet:
        if not self._class_hooks:
            return frozenset()
        hooks: set[str] = set()
        for v in values:
            if not v.is_closed_exact():
                return frozenset()
            for aid in v.v_exact:
                a = self._intern.get_atom(_Aid(aid))
                cls = a.qualname if a.kind is _C else a.class_qualname
                if cls is not None and cls in self._class_hooks:
                    hooks.update(self._class_hooks[cls])
        return frozenset(hooks)

    def branch_pruner(self, metrics: tm.TelemetrySink, timeout_ms: int) -> _TimedPruner:
        return _TimedPruner(self, metrics, timeout_ms)

    def chain_checker(self, metrics: tm.TelemetrySink, timeout_ms: int) -> isr.CheckCallChain:
        def check(path: Sequence[isr.ResolvedSliceCall], state: _State) -> bool:
            if not path:
                return True
            t0, cnt = perf_counter_ns(), (("smt_chains_checked", 1), ("chain_hops", len(path)))
            ok = self.is_chain_feasible(path, state, timeout_ms=timeout_ms)
            tm.emit_metric_safe(metrics, "Stage2_SMT", "chain_check", t0, cnt)
            return ok

        return check

    def is_branch_prunable(
        self,
        jump_stmt: _Jump,
        polarity: bool,
        state: _State | DeferredBranchState,
        target_cls_hooks: _FSet = frozenset(),
        operand_cls_hooks: _FSet = frozenset(),
        timeout_ms: int = 50,
        *,
        frame: _GuardFrame | None = None,
    ) -> bool:
        sc, gd, f = None, None, None
        if frame is not None:
            sc, prove = frame
            ok, gd = prove(jump_stmt, polarity, None)
            if not ok:
                return False
        st = state.read() if isinstance(state, DeferredBranchState) else state
        if gd is not None and sc is not None:
            f = self._path_formula(
                sc, gd, _history(jump_stmt, gd, st, prove), st, operand_cls_hooks
            )
        f = f or self._single_guard(jump_stmt, polarity, st, (target_cls_hooks, operand_cls_hooks))
        return f is not None and self._solve(f, timeout_ms) is pr.SolveStatus.UNSAT

    def _single_guard(self, jmp: _Jump, pol: bool, st: _State, hks: _Hks) -> _FOpt:
        kind, vals, (th, oh) = jmp.raw_pred_kind.lower(), _operand_vals(jmp, st), hks
        it = self._intern
        if kind in {"isinstance", "issubclass"} and len(vals) == 2:
            th |= self._hooks_for(vals[1:])
        if kind in _HOOK_OPS:
            oh |= self._hooks_for(vals)
        nk = _norm_none(kind, vals, it)[0]
        if check_predicate_safety_exemption(nk, vals, th, oh, it, st.alloc_counts).exempted:
            return None
        s = _closed_singletons(vals)
        if s and (tr := _predicate_truth(kind, s, it)) is not None:
            t = f"truth:{jmp.stmt_id}"
            return _boolean_path(t, pol, (pr.EqLiteral(t, str(tr), True),))
        return self._finite_set_guard(jmp, kind, pol, vals, st)

    def _finite_set_guard(self, j: _Jump, k: str, p: bool, vs: _Vals, st: _StOpt = None) -> _FOpt:
        if not vs or any(not v.is_closed_exact() or not 1 <= len(v.v_exact) <= 16 for v in vs):
            return None
        out = self._guard_outcomes(k, vs, st)
        return None if out is None else _domain_formula(f"tag:{j.stmt_id}", p, out)

    def _unary_out(self, kind: str, val: _Val) -> _Out:
        out, it = list[tuple[str, bool]](), self._intern
        for a in val.v_exact:
            if kind in {"is_none", "is_not_none"}:
                d = it.get_atom(_Aid(a))
                m = "m" if d.kind in _META_KINDS else d.class_qualname
                if (t := _BUILTIN_TYPES.get(d.kind) or m) is None:
                    return None
                out.append((f"cls:{t}", (t == "builtins.NoneType") == (kind == "is_none")))
            elif (r := _predicate_truth(kind, (_Aid(a),), it)) is not None:
                out.append((f"atom:{a}", r))
            else:
                return None
        return out

    def _guard_outcomes(self, kind: str, vals: _Vals, st: _StOpt) -> _Out:
        kind, vals = _norm_none(kind, vals, self._intern)
        if len(vals) == 1:
            return self._unary_out(kind, vals[0])
        if len(vals) != 2:
            return None
        out, it, is_t = list[tuple[str, bool]](), self._intern, kind in _TYPE_KINDS
        for a in vals[0].v_exact:
            for b in vals[1].v_exact:
                aid, bid = _Aid(a), _Aid(b)
                r = None if is_t else _predicate_truth(kind, (aid, bid), it)
                rs = _type_pair(kind, aid, bid, st, it) if is_t else (None if r is None else [r])
                if rs is None:
                    return None
                out.extend((f"atom:{a}", x) for x in rs)
        return out

    def _path_formula(
        self, sc: cfg.ScopeId, gd: cfg.EdgeGuardSpec, hist: _Hist, st: _State, hk: _FSet
    ) -> _FOpt:
        val = cast(_Val, st.env_map.get((sc, gd.subject_var), _BOTTOM))
        oh, pk = hk | self._hooks_for((val,)), gd.pred_kind.value
        if (
            check_predicate_safety_exemption(
                pk, (val,), frozenset(), oh, self._intern, st.alloc_counts
            ).exempted
            or not val.v_exact
        ):
            return None
        kinds = {self._intern.get_atom(_Aid(a)).kind for a in val.v_exact}
        term = f"scope:{sc}:binding:{gd.subject_var}"
        if (gd.pred_kind, kinds) == (_GK.TRUTH, {_B}):
            facts = tuple(pr.EqLiteral(term, str(i.polarity), True) for i in hist)
            return _boolean_path(term, gd.polarity, facts) if facts else None
        if gd.pred_kind is _GK.CMP_ORDER and kinds <= _NATIVE_INTS:
            return _integer_path(term, sc, st, self._intern, gd, hist)
        return None

    def is_chain_feasible(
        self,
        hops: Sequence[hhc.CallChainHop | isr.ResolvedSliceCall],
        entry_state: _State,
        timeout_ms: int = 30,
    ) -> bool:
        facts, active = [pr.EqLiteral("True", "False", False)], set[str]()
        empty_hks: _Hks = (frozenset(), frozenset())
        for idx, hop in enumerate(hops):
            sig, has_rv = hop.callee_scope.param_sig, hop.receiver_atom is not None
            if sig and not encode_pep570_binding(hop.call_stmt, sig, has_rv, None, None)[0]:
                return False
            for step, (g, pol) in enumerate(hop.guard_preds):
                ht = f"hop:{idx}:guard:{g.stmt_id}:{step}"
                facts.append(pr.EqLiteral(ht, str(pol), True))
                gf = self._single_guard(g, pol, entry_state, empty_hks)
                if gf is not None and self._native.solve(gf, 5) is pr.SolveStatus.UNSAT:
                    facts.append(pr.EqLiteral(ht, str(not pol), True))
            cn = hhc._closed_receiver_class(hop.receiver_atom, entry_state, self._intern)
            if hop.receiver_atom is not None and cn is not None:
                active.add(cn)
                tt = f"typeof:{hop.receiver_atom}"
                uf = (pr.UFApplication(tt, "typeof", (f"receiver:{hop.receiver_atom}",)),)
                facts.append(pr.EqLiteral(tt, f"class:{cn}", True, uf))
        c_eqs, c_cls = hhc._cross_hop_receiver_constraints(hops, entry_state, self._intern, active)
        facts.extend(c_eqs)
        order = tuple(
            pr.DiffConstraint(f"enter:{i}", f"enter:{i + 1}", -1) for i in range(len(hops))
        )
        f = hhc._chain_formula(
            hops, order, tuple(facts), entry_state, self._intern, self._class_hooks, c_cls
        )
        return self._solve(f, timeout_ms) is not pr.SolveStatus.UNSAT
