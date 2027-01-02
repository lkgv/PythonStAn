"""Shape-only argument evidence for calls separated by a carrier.

Unknown aggregates admit a family of shapes. A candidate must permit a
single shape satisfying all signatures involved in the same class call.
The native binder decides every concrete trial. No abstract value is written.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from typing import NamedTuple

from pythonstan.tcb_core.gates.indirection_v31.operand_links import OperandLinks
from pythonstan.tcb_core.gates.indirection_v31.p03_support import Token, ir
from pythonstan.tcb_core.global_base.call_bind_processor import (
    BindingPlan,
    CallArguments,
    CallBindingError,
    CallBindProcessor,
)

LIMIT = 96


class Failure(Exception):
    """A contradiction is stronger than lacking a supported source path."""

    def __init__(self, reason, *, contradiction=False):
        self.reason = reason
        self.contradiction = contradiction
        super().__init__(reason)


def need(ok, reason):
    if not ok:
        raise Failure(reason)


def possible(ok, reason):
    if not ok:
        raise Failure(reason, contradiction=True)


def receipt(op, site, name, *gaps):
    return Token("proof", name).hop(op, site, name, *gaps)


def scalar(name):
    return Token("value", name)


class Keywords(NamedTuple):
    items: tuple = ()
    unknown: bool = False
    absent: frozenset = frozenset()

    @property
    def names(self):
        return frozenset(label for label, _ in self.items)

    def state(self, key):
        if key in self.names:
            return True
        if not self.unknown or key in self.absent:
            return False
        return None

    def assume(self, key, present):
        value = self.state(key)
        possible(value is None or value == present, "guard_conflict")
        if value is not None:
            return self
        if present:
            return self._replace(items=(*self.items, (key, scalar(key))))
        return self._replace(absent=self.absent | {key})

    def combine(self, other, *, overlay=False):
        """Python dict updates replace entries. Calls reject duplicates."""
        result = dict(self.items)
        if not overlay:
            possible(not self.names.intersection(other.names), "duplicate_keyword")
        elif other.unknown:
            for k in self.names - other.absent - other.names:
                result[k] = scalar(k)
        result.update(other.items)
        need(len(result) <= LIMIT, "keyword_bound")
        if self.unknown and other.unknown:
            absent = self.absent.intersection(other.absent)
        else:
            absent = self.absent if self.unknown else other.absent
        return Keywords(
            tuple(result.items()),
            self.unknown or other.unknown,
            frozenset(absent.difference(result)),
        )

    def capture(self, signature):
        consumed = set(signature.pos_or_kw_params) | set(signature.kwonly_params)
        items = tuple((name, v) for name, v in self.items if name not in consumed)
        return Keywords(items, self.unknown, frozenset(self.absent | consumed))

    def without(self, key):
        return Keywords(
            tuple((k, v) for k, v in self.items if k != key),
            self.unknown,
            frozenset(self.absent | {key}),
        )


@dataclass(frozen=True, slots=True)
class Shape:
    # None denotes an unbounded positional expansion with lower bound zero.
    pos: tuple = ()
    kw: Keywords = Keywords()
    proof: Token = Token("proof", "arguments")

    @property
    def open(self):
        return None in self.pos or self.kw.unknown

    @property
    def minimum(self):
        return sum(val is not None for val in self.pos)

    @property
    def prefix(self):
        return self.pos.index(None) if None in self.pos else len(self.pos)

    def conditioned(self, key, present, site):
        unknown = self.kw.state(key) is None
        kw = self.kw.assume(key, present)
        gaps = ("branch-condition",) if unknown else ()
        tag = "has-key" if present else "lacks-key"
        return replace(self, kw=kw, proof=self.proof.hop(tag, site, key, *gaps))

    def args_after(self, count):
        if count <= self.prefix:
            return self.pos[count:]
        # A leading hole may consume an uncertain share of the explicit tail.
        # Preserve its minimum length. Never invent a class-valued operand.
        return (None, *(scalar("positional") for _ in range(max(self.minimum - count, 0))))

    def with_count(self, count):
        extra = count - self.minimum
        need(extra >= 0, "bad_completion")
        items = []
        for val in self.pos:
            if val is None:
                items.extend(scalar("open-positional") for _ in range(extra))
                extra = 0
            else:
                items.append(val)
        need(not extra, "bad_completion")
        return tuple(items)


class Function(NamedTuple):
    scope: object
    receiver: Token | None

    @property
    def name(self):
        return self.scope.qualname if self.scope is not None else "builtins.object.__init__"

    @property
    def signature(self):
        if self.scope is None:
            return ir.ParamSigSpec(
                posonly_params=(),
                pos_or_kw_params=(),
                vararg_name=None,
                kwonly_params=(),
                kwarg_name=None,
                default_init_vars=(),
            )
        return self.scope.param_sig

    @property
    def fixed(self):
        return len((*self.signature.posonly_params, *self.signature.pos_or_kw_params)) - int(
            self.receiver is not None
        )


@dataclass(frozen=True, slots=True)
class Frame:
    fn: object
    site: int
    entries: tuple
    proof: Token
    open: bool
    completion: tuple[int, tuple[str, ...]]

    def get(self, name):
        return dict(self.entries).get(name)


class Binder:
    def __init__(self, counters=None):
        self.native = CallBindProcessor()
        self.stats = counters if counters is not None else Counter()

    @staticmethod
    def _required(target, count, kw):
        sig = target.signature
        slots = (*sig.posonly_params, *sig.pos_or_kw_params)
        assigned = set(slots[: count + int(target.receiver is not None)])
        accepted = set(sig.pos_or_kw_params) | set(sig.kwonly_params)
        return accepted - assigned - kw.names - set(dict(sig.default_init_vars))

    def _trial(self, target, pos, kw):
        self.stats["native_trials"] += 1
        owners = OperandLinks()
        atom = owners.mark

        defaults = {raw: atom(scalar("default")) for _, raw in target.signature.default_init_vars}
        recv = atom(target.receiver) if target.receiver is not None else None
        args = CallArguments(tuple(atom(v) for v in pos), tuple((k, atom(v)) for k, v in kw))
        plan = self.native.bind_call_arguments(target.signature, args, defaults, bound_self=recv)
        if isinstance(plan, BindingPlan):
            self.stats["native_success"] += 1
            return owners.named(plan.named)
        if isinstance(plan, CallBindingError):
            self.stats["native_errors"] += 1
            return plan.kind.value
        raise Failure("indeterminate_native_plan")

    def fit(self, targets, shape, site):
        need(targets and all(t.signature for t in targets), "signature_unavailable")
        need(len(shape.pos) + len(shape.kw.items) <= LIMIT, "shape_bound")
        need(all(t.fixed <= LIMIT for t in targets), "signature_bound")
        # With only arity, defaults and keyword constraints a longer completion
        # is equivalent after the last fixed positional slot across all targets.
        minimum = shape.minimum
        ceiling = max([minimum, *(t.fixed for t in targets)]) if None in shape.pos else minimum
        failure = "joint_shape_conflict"
        for count in range(minimum, ceiling + 1):
            pos = shape.with_count(count)
            labels = set()
            if shape.kw.unknown:
                for t in targets:
                    labels.update(self._required(t, count, shape.kw))
            if labels.intersection(shape.kw.absent):
                failure = "required_keyword_excluded"
                continue
            kws = (*shape.kw.items, *((k, scalar("open-keyword")) for k in sorted(labels)))
            trial = []
            for t in targets:
                row = self._trial(t, pos, kws)
                if type(row) is str:
                    failure = row
                    break
                trial.append(row)
            else:
                frames = []
                for t, values in zip(targets, trial, strict=True):
                    named = []
                    sig = t.signature
                    seq = (*sig.posonly_params, *sig.pos_or_kw_params)
                    for name, val in values:
                        if (
                            name in seq
                            and seq.index(name) >= shape.prefix + int(t.receiver is not None)
                            and None in shape.pos
                            and name not in shape.kw.names
                        ):
                            val = scalar("uncertain-positional")
                        named.append((name, val))
                    if sig.vararg_name:
                        skip = max(0, t.fixed)
                        tail = shape.args_after(skip)
                        named.append((sig.vararg_name, Token("tuple", sig.vararg_name, data=tail)))
                    if sig.kwarg_name:
                        named.append(
                            (
                                sig.kwarg_name,
                                Token("mapping", sig.kwarg_name, data=shape.kw.capture(sig)),
                            )
                        )
                    gaps = []
                    if None in shape.pos:
                        gaps.append("open-positional")
                    if shape.kw.unknown:
                        gaps.append("open-keywords")
                    proof = shape.proof.hop(
                        "possible-bind" if shape.open else "bind", site, t.name, *gaps
                    )
                    completion = count, tuple(sorted(k for k, _ in kws))
                    frames.append(Frame(t.scope, site, tuple(named), proof, shape.open, completion))
                self.stats["open_plans" if shape.open else "feasible_plans"] += 1
                return tuple(frames)
        self.stats["contradictory_plans"] += 1
        if shape.open:
            self.stats["open_conflict_rejected"] += 1
        raise Failure(failure, contradiction=True)

    def bind(self, target, shape, site):
        return self.fit((target,), shape, site)[0]
