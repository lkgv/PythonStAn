"""Admission checks for source-grounded heuristic proposals. No path here certifies a target."""

from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.frontend.semantic_index_v31 import Call, Definition, Lens, dotted


@dataclass(frozen=True, slots=True)
class Verdict:
    accepted: bool
    reason: str
    target: str = ""
    support: str = ""
    omega: tuple[str, ...] = ()


def _binding(fn: Definition, site: Call, lens: Lens) -> int:
    if not fn.owner:
        return 0
    decorators = {dotted(d).rsplit(".", 1)[-1] for d in fn.node.decorator_list}
    if "staticmethod" in decorators:
        return 0
    if "classmethod" in decorators or fn.short in {"__init__", "__new__"}:
        return 1
    if lens.resolve(site.host.module, site.receiver, lens.classes):
        return 0
    return 1


def shape_matches(args: ast.arguments, npos: int, named: tuple[str, ...]) -> bool:
    """Check a *known* argument shape without evaluating defaults or target code."""
    pos = [a.arg for a in (*args.posonlyargs, *args.args)]
    if npos > len(pos) and args.vararg is None:
        return False
    regular = {a.arg for a in args.args}
    poskeys = set(pos[:npos]) & regular
    kwonly = {a.arg for a in args.kwonlyargs}
    if len(set(named)) != len(named) or poskeys.intersection(named):
        return False
    if args.kwarg is None and set(named) - regular - kwonly:
        return False
    return _has_required(args, npos, named, pos)


def _has_required(args, npos, named, pos):
    required = pos[: len(pos) - len(args.defaults)]
    for i, key in enumerate(required):
        if i >= npos and (key not in named or i < len(args.posonlyargs)):
            return False
    return all(
        a.arg in named or default is not None
        for a, default in zip(args.kwonlyargs, args.kw_defaults)
    )


def known_receiver(site: Call, lens: Lens):
    if site.kind != "method":
        return ""
    mod = site.host.module
    if isinstance(site.node.func, ast.Attribute) and isinstance(site.node.func.value, ast.Call):
        value = site.node.func.value
        if dotted(value.func) == "super" and site.host.owner:
            return ""
        return lens.resolve(mod, dotted(value.func), lens.classes) or ""
    return lens.resolve(mod, site.receiver, lens.classes) or ""


def _method_witness(site, fn, lens):
    recv = known_receiver(site, lens)
    if recv and fn.owner not in {recv, *lens.ancestry(recv)}:
        return False
    if site.receiver in ("self", "cls") and site.host.owner:
        return (
            fn.owner == site.host.owner
            or fn.owner in lens.ancestry(site.host.owner)
            or site.host.owner in lens.ancestry(fn.owner)
        )
    if site.receiver == "super()" and site.host.owner:
        return fn.owner in lens.ancestry(site.host.owner)
    if not fn.owner:
        return (
            lens.resolve(site.host.module, site.receiver + "." + site.requested, lens.defs)
            == fn.name
        )
    return True


def _matches(site, fn, lens):
    if site.requested == fn.short:
        if site.kind == "method":
            return _method_witness(site, fn, lens)
        expected = lens.resolve(site.host.module, site.requested, lens.defs)
        return not fn.owner and (not expected or expected == fn.name)
    if fn.short in {"__init__", "__new__"} and fn.owner:
        owner = lens.resolve(site.host.module, dotted(site.node.func), lens.classes)
        return owner == fn.owner
    return False


def admit(site: Call, proposal: str, lens: Lens, *, closed=False, ports=()) -> Verdict:
    if closed:
        return Verdict(False, "closed shield")
    if lens.calls.get(site.site) is not site:
        return Verdict(False, "foreign site")
    if type(proposal) is not str or proposal not in lens.defs or proposal in lens.ambiguous:
        return Verdict(False, "unknown symbol")
    fn = lens.defs[proposal]
    if fn.owner in lens.ambiguous or not _matches(site, fn, lens):
        return Verdict(False, "receiver or dispatch mismatch")
    return _admit_signature(fn, site, lens, ports)


def _admit_signature(fn, site, lens, ports):
    if any(isinstance(a, ast.Starred) for a in site.node.args) or any(
        k.arg is None for k in site.node.keywords
    ):
        return Verdict(False, "unknown expansion")
    if any(
        dotted(d).rsplit(".", 1)[-1]
        not in {"classmethod", "staticmethod", "abstractmethod", "final"}
        for d in fn.node.decorator_list
    ):
        return Verdict(False, "opaque decorator")
    positional = len(site.node.args) + _binding(fn, site, lens)
    names = tuple(k.arg for k in site.node.keywords if k.arg is not None)
    if not shape_matches(fn.node.args, positional, names):
        return Verdict(False, "arity or keyword")
    return Verdict(
        True,
        "compatible only",
        fn.name,
        "V_H",
        tuple(sorted(set(ports) | {"unresolved dispatch"})),
    )

def override_family(lens: Lens, targets: tuple[str, ...]) -> bool:
    """Require an actual selected declaration and its overrides, not a common spelling."""
    if not 2 <= len(targets) <= 3 or len(set(targets)) != len(targets):
        return False
    if any(q not in lens.defs or q in lens.ambiguous for q in targets):
        return False
    group = [lens.defs[q] for q in targets]
    if len({fn.short for fn in group}) != 1:
        return False
    return _related(lens, group)


def _related(lens, group):
    owners = {fn.owner for fn in group}
    if len(owners) != len(group) or not owners <= lens.classes.keys():
        return False
    if any(owner in lens.ambiguous or owner in lens.ancestry(owner) for owner in owners):
        return False
    return any(
        all(cls == base or base in lens.ancestry(cls) for cls in owners) for base in owners
    )


def admit_set(site: Call, targets: tuple[str, ...], lens: Lens, *, closed=False):
    """Reject the whole set if any alternative lacks individually admissible evidence."""
    if type(targets) is not tuple or not 1 <= len(targets) <= 3:
        return (), "bad cardinality"
    if any(type(q) is not str for q in targets) or len(set(targets)) != len(targets):
        return (), "duplicate or malformed symbol"
    if len(targets) > 1 and (site.kind != "method" or not override_family(lens, targets)):
        return (), "no override relationship"
    accepted = []
    for q in targets:
        verdict = admit(site, q, lens, closed=closed)
        if not verdict.accepted:
            return (), verdict.reason
        accepted.append(verdict)
    return tuple(accepted), "compatible only"
