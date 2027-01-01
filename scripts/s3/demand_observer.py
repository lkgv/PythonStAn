"""Observe the final location of a failed proof step and the actual bound operand.

This adapter is external to the checker. It receives no runtime trace, expected
answer, heuristic vote journal or evaluation label. Only counters, source
locations of verifier checks and within-offer indices leave the worker.
"""

from __future__ import annotations

from collections import Counter
from contextlib import ExitStack, contextmanager
from time import process_time_ns
from unittest.mock import patch

from scripts.s3.sprint_telemetry import location
from scripts.v31.native import canonical

from pythonstan.tcb_core.gates import property_call_v31 as prop
from pythonstan.tcb_core.gates.recent_object_v31 import Refused


def positions(members, targets):
    selected = {canonical(n) for n in targets}
    offered = sorted({canonical(n) for n in members})
    return (
        len(offered),
        tuple(i for i, name in enumerate(offered) if name in selected),
        len(selected),
    )


class Detail:
    def __init__(self):
        self.events = Counter()
        self.approved = Counter()
        self.overhead = 0
        self.site = None
        self.phase = None

    def report(self):
        assert self.site is self.phase is None
        return dict(
            observer_cpu_ns=self.overhead,
            outcomes=[[*k, n] for k, n in sorted(self.events.items())],
            approvals=[
                [mode, site, count, list(indices), distinct, n]
                for (mode, site, count, indices, distinct), n in sorted(self.approved.items())
            ],
        )

    def count(self, name, error=None):
        start = process_time_ns()
        verdict = location(error) if error is not None else "pass"
        self.events[self.site[0], self.site[1], self.phase, name, verdict] += 1
        self.overhead += process_time_ns() - start

    def reward(self, ctx, matching, proof):
        start = process_time_ns()
        members = [n for q in matching for n in q.members]
        targets = [ctx.slots.get_atom(use.target).qualname for use in proof.uses]
        self.approved[(*self.site, *positions(members, targets))] += 1
        self.overhead += process_time_ns() - start

    def outer(self, fn, dependency):
        def check(ctx, unit, call, matching, label, base):
            if matching is None:
                return fn(ctx, unit, call, matching, label, base)
            start = process_time_ns()
            category = "guided" if matching else "scan"
            if matching and isinstance(matching[0], dependency):
                category = "predecessor"
            self.site = category, call.stmt_id
            self.phase = "candidate"
            self.overhead += process_time_ns() - start
            try:
                value = fn(ctx, unit, call, matching, label, base)
            except Refused as exc:
                self.count("extension", exc)
                raise
            else:
                self.reward(ctx, matching, value)
                self.count("extension")
                return value
            finally:
                self.site = self.phase = None

        return check

    def wrapper(self, fn, name, *, tier=False):
        def observe(*args, **kwargs):
            if self.site is None:
                return fn(*args, **kwargs)
            before = self.phase
            if tier:
                self.phase = name
            try:
                value = fn(*args, **kwargs)
            except Refused as exc:
                self.count(name, exc)
                raise
            else:
                self.count(name)
                return value
            finally:
                self.phase = before

        return observe

    @contextmanager
    def capture(self):
        # The caller has already selected the immutable D engine.
        from pythonstan.tcb_core.gates import (
            demand_dispatch_v31 as d,
            demand_frontier_v31 as frontier,
        )

        with ExitStack() as stack:

            def hook(module, attr, label, *, tier=False):
                wrapped = self.wrapper(getattr(module, attr), label, tier=tier)
                stack.enter_context(patch.object(module, attr, wrapped))

            stack.enter_context(
                patch.object(prop, "_verify", self.outer(prop._verify, frontier.Dependency))
            )
            hook(prop, "_primary", "original", tier=True)
            hook(d, "search", "retry", tier=True)
            hook(d.paths, "_choices", "choices")
            hook(d.paths, "_targets", "targets")
            hook(d.paths, "_sites", "sites")
            hook(d.member, "_origin", "source")
            hook(d.member, "_positive", "member")
            hook(d, "_branch", "bind")
            hook(d, "_result", "guard")
            for module, name in (
                (d.fields, "field"),
                (d.slots, "slot"),
                (d.delegated, "super"),
                (d.registry, "registry"),
                (d.namespace, "namespace"),
                (d.helper, "factory"),
                (d.copies, "copy"),
                (d.components, "component"),
            ):
                hook(module, "prove", name)
            yield
