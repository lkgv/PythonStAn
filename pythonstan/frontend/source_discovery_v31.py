"""Supplemental source navigation for class queries. Never used to prove dispatch."""

from __future__ import annotations

import ast
from collections import defaultdict


def _all_assignment(stmt):
    return isinstance(stmt, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id == "__all__" for t in stmt.targets
    )


def _exported(tree):
    """Accept an explicit finite list only. Do not evaluate module code or infer star exports."""
    claims = [st.value for st in tree.body if _all_assignment(st)]
    if len(claims) != 1 or not isinstance(claims[0], (ast.List, ast.Tuple)):
        return ()
    if not all(isinstance(v, ast.Constant) and type(v.value) is str for v in claims[0].elts):
        return ()
    return tuple(v.value for v in claims[0].elts if v.value.isidentifier())


def _inventory(lens):
    stars = defaultdict(set)
    for mod, tree in lens.modules.items():
        for st in tree.body:
            if isinstance(st, ast.ImportFrom) and any(a.name == "*" for a in st.names):
                origin = lens._imports(mod, ast.Module([st], []), mod in lens.packages)
                source = origin["*"].removesuffix(".*")
                if source not in lens.modules:
                    continue
                for key in _exported(lens.modules[source]):
                    stars[mod, key].add(source + "." + key)
    return stars


def _resolve(lens, stars, qualified):
    seen = set()
    while len(seen) < 16 and qualified not in seen and qualified not in lens.ambiguous:
        if qualified in lens.classes:
            return qualified
        seen.add(qualified)
        mod, _, name = qualified.rpartition(".")
        if mod not in lens.modules:
            break
        names = set(stars.get((mod, name), ()))
        if explicit := lens.imports[mod].get(name):
            names.add(explicit)
        if len(names) != 1:
            break
        qualified, = names
    return None


def edges(lens):
    """Resolve nested bases in their real module, then unique source re-exports."""
    stars = _inventory(lens)
    result = {}
    for q, parents in lens.parents.items():
        mod = lens.class_modules[q]
        related = set()
        for name in parents:
            target = lens.resolve(mod, name, lens.classes)
            if target is None and name.isidentifier():
                target = _resolve(lens, stars, mod + "." + name)
            if target in lens.classes and target not in lens.ambiguous and target != q:
                related.add(target)
        result[q] = frozenset(related)
    return result
