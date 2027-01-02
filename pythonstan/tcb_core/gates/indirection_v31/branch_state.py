"""Separate the local state of independent source-interpreter branches."""

from __future__ import annotations


from abc import ABC, abstractmethod


class BranchValue(ABC):
    """An identity-bearing record that owns part of the simulated heap."""

    __slots__ = ()

    @abstractmethod
    def fork(self, visit):
        """Copy this record with links translated by the branch visitor."""


class _Branch:
    def __init__(self):
        self.records = {}
        self.containers = {}
        self.pending = []

    def visit(self, item):
        if isinstance(item, BranchValue):
            if item not in self.records:
                self.records[item] = item.fork(self.visit)
            return self.records[item]
        if type(item) in (tuple, list, dict):
            return self.container(item)
        # Signed IR units, proofs, names, literal values and tokens are
        # borrowed. They are never mutable storage of a trial.
        return item

    def container(self, items):
        # Distinct records may hold the very same list or closure environment.
        # These containers have no value-based key. Group by shape to keep
        # identity checks local without assigning addresses to them.
        bucket = self.containers.setdefault((type(items), len(items)), [])
        for source, target in bucket:
            if items is source:
                return target
        if type(items) is tuple:
            target = tuple(self.visit(x) for x in items)
        else:
            target = [] if type(items) is list else {}
            self.pending.append((items, target))
        bucket.append((items, target))
        return target

    def finish(self):
        # Records and tuples can form cycles only through mutable storage.
        # Fill that storage after recording its owners, including self-links.
        while self.pending:
            source, target = self.pending.pop()
            if type(source) is list:
                target.extend(self.visit(x) for x in source)
            else:
                # Environments and fields have immutable names as keys.
                target.update((key, self.visit(x)) for key, x in source.items())


def fork(root):
    """Retain aliases within this branch, isolate writes from every sibling."""
    branch = _Branch()
    result = branch.visit(root)
    branch.finish()
    return result
