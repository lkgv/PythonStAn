"""Memoize lexical projections within one immutable client read."""
from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.graph.cfg_model import ScopeId
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal

_Returns = Mapping[ScopeId, ProductLatticeVal]
_Facts = dict[str, ProductLatticeVal]


def _param_names(scope: ir.IRScopeUnit) -> tuple[str, ...]:
    if (sig := scope.param_sig) is None:
        return ()
    req = sig.posonly_params + sig.pos_or_kw_params + sig.kwonly_params
    return (*req, *(n for n in (sig.vararg_name, sig.kwarg_name) if n is not None))


class _Observed(Mapping[ScopeId, ProductLatticeVal]):
    """Observe every key lookup, including absence. Track length separately."""

    def __init__(self, values: _Returns) -> None:
        self.values_by_id = values
        self.reads: set[ScopeId] = set()
        self.size: int | None = None
        self.nonempty: bool | None = None

    def __getitem__(self, key: ScopeId) -> ProductLatticeVal:
        self.reads.add(key)
        return self.values_by_id[key]

    def __iter__(self) -> Iterator[ScopeId]:
        self.size = len(self.values_by_id)
        self.reads.update(self.values_by_id)
        return iter(self.values_by_id)

    def __bool__(self) -> bool:
        self.nonempty = bool(self.values_by_id)
        return self.nonempty

    def __len__(self) -> int:
        self.size = len(self.values_by_id)
        return self.size


@dataclass(frozen=True, slots=True)
class _Projection:
    size: int | None
    nonempty: bool | None
    dependencies: tuple[tuple[ScopeId, ProductLatticeVal | None], ...]
    facts: _Facts

    def current(self, values: _Returns) -> bool:
        if self.nonempty is not None and bool(values) != self.nonempty:
            return False
        if self.size is not None and len(values) != self.size:
            return False
        return all(values.get(k) == old for k, old in self.dependencies)


class ScopeProjections:
    """Return dependencies may change in each of the three existing passes."""

    def __init__(self) -> None:
        self.memo: dict[ScopeId, _Projection] = {}

    def get(
        self, sid: ScopeId, values: _Returns, project: Callable[[_Returns], _Facts],
    ) -> _Facts:
        prev = self.memo.get(sid)
        if prev is not None and prev.current(values):
            return prev.facts
        selected = _Observed(values)
        facts = project(selected)
        inputs = tuple((k, values.get(k)) for k in sorted(selected.reads))
        self.memo[sid] = _Projection(selected.size, selected.nonempty, inputs, facts)
        return facts
