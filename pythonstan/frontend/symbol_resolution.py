"""Resolve static imports with cycle protection and exact alias precedence."""
from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from pythonstan.tcb_core.lattice.intern_table import AtomId

if TYPE_CHECKING:
    from pythonstan.frontend.symbol_index import ProjectSymbolIndex


def _expand_alias(name: str, links: Mapping[str, set[str]]) -> tuple[str, set[str]]:
    prefix = name
    while prefix:
        if prefix in links:
            return prefix, {target + name[len(prefix) :] for target in links[prefix]}
        prefix = prefix.rpartition(".")[0]
    return "", set()


def resolve_atoms(index: ProjectSymbolIndex, qualname: str) -> set[AtomId]:
    work: list[tuple[str, frozenset[str]]] = [(qualname, frozenset())]
    seen = set()
    candidates: set[AtomId] = set()
    while work:
        name, traversed = work.pop()
        # An exact alias has no inherited suffix, so all paths share its state.
        if name in index._reexport_links:
            traversed = frozenset()
        if (name, traversed) in seen:
            continue
        seen.add((name, traversed))
        direct = index._direct_symbols.get(name)
        prefix, targets = _expand_alias(name, index._reexport_links)
        if direct is not None:
            candidates.add(direct.atom_id)
            if prefix not in index._star_aliases:
                continue
        namespace = index._namespaces.get(name)
        if namespace is not None and (not targets or prefix in index._star_aliases):
            candidates.add(namespace)
        if prefix not in traversed:
            work.extend((target, traversed | {prefix}) for target in targets)
    return candidates
