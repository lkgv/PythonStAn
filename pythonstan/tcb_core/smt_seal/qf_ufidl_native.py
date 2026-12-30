"""Native decision procedure for ground uninterpreted functions and IDL."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeAlias

from pythonstan.tcb_core.protocols import (
    DiffConstraint,
    EqLiteral,
    QFUFIDLFormula,
    QFUFIDLSolverBackend,
    SolveStatus,
)

_Edge: TypeAlias = tuple[int, int, int]
_Edges: TypeAlias = tuple[_Edge, ...]
_Application: TypeAlias = tuple[int, int, tuple[int, ...]]


class _DeadlineExceeded(Exception):
    """Signal that the caller's solver deadline elapsed."""


def _check_deadline(deadline_ns: int | None) -> None:
    if deadline_ns is not None and time.perf_counter_ns() >= deadline_ns:
        raise _DeadlineExceeded


def bellman_ford_has_negative_cycle(
    num_vars: int, edges: Sequence[_Edge], *, deadline_ns: int | None = None
) -> bool:
    """Check directed (source, destination, weight) edges with an optional deadline."""
    outgoing: list[list[tuple[int, int]]] = [[] for _ in range(num_vars)]
    for source, target, weight in edges:
        outgoing[source].append((target, weight))
    queue = deque(range(num_vars))
    queued = [True] * num_vars
    distances = [0] * num_vars
    path_lengths = [0] * num_vars
    while queue:
        _check_deadline(deadline_ns)
        predecessor = queue.popleft()
        queued[predecessor] = False
        for successor, weight in outgoing[predecessor]:
            candidate = distances[predecessor] + weight
            if candidate >= distances[successor]:
                continue
            distances[successor] = candidate
            # Track the number of edges in the improving path. Queue scheduling
            # alone does not establish a negative cycle.
            path_lengths[successor] = path_lengths[predecessor] + 1
            if path_lengths[successor] >= num_vars:
                return True
            if not queued[successor]:
                queue.append(successor)
                queued[successor] = True
    return False


class _UnionFind:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))
        self.ranks = [0] * size

    def find(self, term: int) -> int:
        while self.parent[term] != term:
            self.parent[term] = self.parent[self.parent[term]]
            term = self.parent[term]
        return term

    def union(self, left: int, right: int) -> bool:
        left, right = self.find(left), self.find(right)
        if left == right:
            return False
        if self.ranks[left] < self.ranks[right]:
            left, right = right, left
        self.parent[right] = left
        if self.ranks[left] == self.ranks[right]:
            self.ranks[left] += 1
        return True


def congruence_closure_consistent(
    num_terms: int,
    eq_pairs: Sequence[tuple[int, int]],
    neq_pairs: Sequence[tuple[int, int]],
    fn_apps: Sequence[_Application],
    *,
    deadline_ns: int | None = None,
) -> bool:
    """Close explicit and functional equalities before checking disequalities."""
    terms = _UnionFind(num_terms)
    for left, right in eq_pairs:
        terms.union(left, right)
    changed = True
    while changed:
        _check_deadline(deadline_ns)
        changed = False
        outputs: dict[tuple[int, tuple[int, ...]], int] = {}
        for result, fn, arguments in fn_apps:
            signature = (fn, tuple(terms.find(arg) for arg in arguments))
            previous = outputs.setdefault(signature, result)
            changed |= terms.union(previous, result)
    return all(terms.find(left) != terms.find(right) for left, right in neq_pairs)


@dataclass(frozen=True, slots=True)
class _GroundFacts:
    count: int
    differences: _Edges
    equalities: tuple[tuple[int, int], ...]
    disequalities: tuple[tuple[int, int], ...]
    applications: tuple[_Application, ...]
    shares_terms: bool


def _ground_facts(
    diffs: tuple[DiffConstraint, ...], literals: tuple[EqLiteral, ...], deadline_ns: int
) -> _GroundFacts:
    terms: dict[str, int] = {}

    def term(name: str) -> int:
        return terms.setdefault(name, len(terms))

    edges = tuple((term(d.v_var), term(d.u_var), d.max_diff) for d in diffs)
    diff_names = frozenset(terms)
    equalities: list[tuple[int, int]] = []
    disequalities: list[tuple[int, int]] = []
    applications: set[_Application] = set()
    functions: dict[tuple[str, int], int] = {}
    uses: set[str] = set()
    for e in literals:
        _check_deadline(deadline_ns)
        pair = (term(e.lhs_term), term(e.rhs_term))
        (equalities if e.is_equal else disequalities).append(pair)
        uses.update((e.lhs_term, e.rhs_term))
        for app in e.uf_apps:
            signature = (app.func_name, len(app.arg_terms))
            fn = functions.setdefault(signature, len(functions))
            applications.add((term(app.result_term), fn, tuple(map(term, app.arg_terms))))
            uses.update((app.result_term, *app.arg_terms))
    return _GroundFacts(
        len(terms),
        edges,
        tuple(equalities),
        tuple(disequalities),
        tuple(sorted(applications)),
        not diff_names.isdisjoint(uses),
    )


def _equality(left: int, right: int) -> _Edges:
    return ((left, right, 0), (right, left, 0))


def _disequality(left: int, right: int) -> tuple[_Edges, ...]:
    return (((left, right, -1),), ((right, left, -1),))


def _congruence_clauses(
    applications: Sequence[_Application], deadline_ns: int
) -> tuple[tuple[_Edges, ...], ...]:
    by_function: dict[int, list[tuple[int, tuple[int, ...]]]] = {}
    clauses: list[tuple[_Edges, ...]] = []
    for result, fn, args in applications:
        previous = by_function.setdefault(fn, [])
        for other, other_args in previous:
            _check_deadline(deadline_ns)
            if result == other:
                continue
            # If the results differ, one or more corresponding arguments must differ.
            options = [_equality(result, other)]
            for left, right in zip(args, other_args, strict=True):
                if left != right:
                    options.extend(_disequality(left, right))
            clauses.append(tuple(options))
        previous.append((result, args))
    return tuple(clauses)


def _mixed_facts_satisfiable(facts: _GroundFacts, deadline_ns: int) -> bool:
    edges = (*facts.differences, *(edge for p in facts.equalities for edge in _equality(*p)))
    clauses = tuple(_disequality(*pair) for pair in facts.disequalities)
    clauses += _congruence_clauses(facts.applications, deadline_ns)
    worklist = [(0, edges)]
    while worklist:
        _check_deadline(deadline_ns)
        index, current = worklist.pop()
        if bellman_ford_has_negative_cycle(facts.count, current, deadline_ns=deadline_ns):
            continue
        if index == len(clauses):
            return True
        worklist.extend((index + 1, (*current, *choice)) for choice in reversed(clauses[index]))
    return False


def _satisfiable(
    diffs: tuple[DiffConstraint, ...], literals: tuple[EqLiteral, ...], deadline_ns: int
) -> bool:
    facts = _ground_facts(diffs, literals, deadline_ns)
    if not congruence_closure_consistent(
        facts.count,
        facts.equalities,
        facts.disequalities,
        facts.applications,
        deadline_ns=deadline_ns,
    ):
        return False
    if bellman_ford_has_negative_cycle(facts.count, facts.differences, deadline_ns=deadline_ns):
        return False
    # With disjoint symbols the finite ground EUF model and the IDL model can
    # coexist. Shared symbols require one integer model satisfying both theories.
    return not facts.shares_terms or _mixed_facts_satisfiable(facts, deadline_ns)


class NativeQFUFIDLSolver(QFUFIDLSolverBackend):
    """Decide formula satisfiability without external libraries or target execution."""

    def solve(self, formula: QFUFIDLFormula, timeout_ms: int = 50) -> SolveStatus:
        """Search feasible alternatives until one succeeds or the budget expires."""
        if timeout_ms <= 0:
            return SolveStatus.UNKNOWN
        deadline_ns = time.perf_counter_ns() + timeout_ms * 1_000_000
        try:
            satisfiable = self._search(formula, deadline_ns)
            _check_deadline(deadline_ns)
        except _DeadlineExceeded:
            return SolveStatus.UNKNOWN
        return SolveStatus.SAT if satisfiable else SolveStatus.UNSAT

    def _search(self, formula: QFUFIDLFormula, deadline_ns: int) -> bool:
        todo = [(0, formula.diff_constraints, formula.eq_literals)]
        while todo:
            _check_deadline(deadline_ns)
            index, diffs, equalities = todo.pop()
            if not _satisfiable(diffs, equalities, deadline_ns):
                continue
            if index == len(formula.disjunctions):
                return True
            for branch_diffs, branch_equalities in reversed(formula.disjunctions[index].branches):
                todo.append((index + 1, (*diffs, *branch_diffs), (*equalities, *branch_equalities)))
        return False
