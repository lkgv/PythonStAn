"""Positive, non-closing release of nested receiver alternatives."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_lexical_v31 import NESTED, Bodies, permitted
from pythonstan.tcb_core.gates.witness_table_v31 import var


@dataclass(frozen=True, slots=True)
class Alternative:
    cls: str
    member: object
    source: str
    rank: tuple


def _label(node):
    word = (
        node.id
        if isinstance(node, ast.Name)
        else node.attr
        if isinstance(node, ast.Attribute)
        else ""
    )
    return word.replace("_", "").lower()


def _feasible(d, m, count, node):
    bound = m.binding != "staticmethod"
    st = d.statement
    params = ((), ()) if d.kind == "getter" else arguments(st)
    if params is not None:
        count["binders"] += 1
        return bind(m, st, None, params, bound=bound) is not None
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return False
    # Only unchanged packs from this inner function support an existential binding.
    stars = {name for name, packed in st.pos_args if packed}
    maps = {name for key, name in st.kw_args if key is None}
    effects = family._side_effects(node, d.source, stars, maps)
    if effects != (set(), set()):
        return False
    site = family.Site(d.host, st, d.load.base_var, "", None, d.label, True)
    return family._shape(site, m, count) is not None


def _visible(d, c, chain):
    seq = chain.local_order(c)
    return any(d.label in chain.w.index.writes.get(b, ()) for b in seq)


class Routes:
    """One immutable lexical revision. Candidate discovery does not inspect directions."""

    def __init__(self, engine, allow):
        self.engine = engine
        self.w = engine.world
        self.ev = engine.ev
        self.allow = allow
        self.bodies = Bodies(self.w, self.ev, allow)
        self.family = family.Domain(self.w, self.ev, allow=allow)
        self.chain = self.family.chain
        self.count = Counter()
        self.names = defaultdict(list)
        for c in sorted(self.w.classes):
            if not self.allow(c):
                continue
            for name in self.w.index.writes.get(c, ()):
                self.names[name].append(c)

    def _lexical(self, d):
        raw = d.load.base_var
        unit = self.bodies.source_owner(d.host, raw)
        if not unit or family._first(unit) != raw or self.w.binding.get((unit.scope_id, raw)):
            return
        owner = self.w.units.get(unit.parent_scope_id)
        if not owner or owner.qualname not in self.w.classes:
            return
        method = self.w.member(owner.qualname, unit.qualname.rpartition(".")[2])
        if not method or method.scope is not unit or method.binding not in ("method", "property"):
            return
        return owner.qualname, unit

    def _actual(self, d):
        shape = self._lexical(d)
        if not shape:
            return
        owner, parent = shape
        members = self.family.desc.get(owner, ())
        if len(members) > 256:
            return
        for c in members:
            item = self.chain.member(c, parent.qualname.rpartition(".")[2])
            if item and item.scope is parent:
                yield c, "lexical" if c == owner else "inherited"

    def _seed(self, d):
        place = var(d.host.scope_id, d.load.base_var)
        for _, _, c, _ in self.ev.anchors.get(place, ()):
            yield c, "native"
        if place in self.ev.known:
            return
        if self._lexical(d):
            yield from self._actual(d)
            return
        if isinstance(d.base, ast.Call):
            c = self.chain.expanded(d.host.module_qualname, d.base.func)
            if c:
                yield c, "constructor"
                return
        options = self.names.get(d.label, ())
        if len(options) > 64:
            self.count["declaration_cap"] += 1
            return
        word = _label(d.base)
        for c in options:
            if len(word) >= 2 and c.rpartition(".")[2].replace("_", "").lower() == word:
                reason = "label"
            elif self.w.classes[c].module_qualname == d.host.module_qualname:
                reason = "module"
            elif len(options) == 1:
                reason = "singleton"
            else:
                reason = "menu"
            yield c, reason

    def _check(self, d, c, node):
        self.count["class_attempts"] += 1
        if c not in self.w.classes or not self.allow(c) or not _visible(d, c, self.chain):
            return
        m = self.chain.member(c, d.label)
        allowed = ("property",) if d.kind == "getter" else ("method", "classmethod", "staticmethod")
        if not m or m.binding not in allowed:
            return
        q = m.scope.qualname
        if len(self.w.keys[q]) != 1 or q in self.w.lens.ambiguous or not self.allow(q):
            return
        if d.kind == "getter":
            fn = self.w.lens.defs.get(q)
            if not fn or len(fn.node.decorator_list) != 1:
                return
            dec = fn.node.decorator_list[0]
            if not isinstance(dec, ast.Name) or dec.id != "property":
                return
        if not _feasible(d, m, self.count, node):
            self.count["binding_refused"] += 1
            return
        return m

    def _menu(self, d, node, uses):
        priority = (
            "native",
            "lexical",
            "constructor",
            "inherited",
            "label",
            "module",
            "singleton",
            "menu",
        )
        per = {}
        seen = set()
        for c, source in self._seed(d):
            if c in seen:
                continue
            seen.add(c)
            m = self._check(d, c, node)
            if not m:
                self.count["refused"] += 1
                continue
            shared = sum(
                any(name in self.w.index.writes.get(b, ()) for b in self.chain.local_order(c))
                for name in uses[d.load.base_var]
                if name != d.label
            )
            rank = (priority.index(source), -shared, -self.family.support[c], family.norm(c))
            key = m.scope.scope_id
            if key not in per or rank < per[key].rank:
                per[key] = Alternative(c, m, source, rank)
        if len(per) > 32:
            self.count["option_cap"] += 1
            return ()
        return tuple(sorted(per.values(), key=lambda alt: alt.rank))

    def menus(self):
        indexed = {}
        for u in self.w.units.values():
            if u.kind is not ir.ScopeKind.FUNCTION or NESTED not in u.qualname:
                continue
            self.count["units"] += 1
            if (node := self.bodies.get(u)) is None:
                continue
            self.count["bodies"] += 1
            uses = defaultdict(set)
            for st in u.stmts:
                if isinstance(st, ir.IRLoadAttr):
                    uses[st.base_var].add(st.attr_name)
            for d in self.bodies.demands(u, node):
                if d.label in family._FORBID:
                    continue
                self.count["demands"] += 1
                choices = self._menu(d, node, uses)
                if not choices:
                    continue
                indexed[d.key] = (d, choices) if d.key not in indexed else None
        for v in indexed.values():
            if not v:
                continue
            self.count["menus"] += 1
            self.count["options"] += len(v[1])
            yield v


def _emit(engine, d, alt, index, count):
    site = d.statement.stmt_id
    member = alt.member
    name = member.scope.qualname
    if site in engine.ev.closed:
        count["closed_conflict"] += 1
        return
    if (site, name) in engine.ev.exact or (site, member.scope.scope_id) in engine.table.events:
        count["covered"] += 1
        return
    action = "inner_" + d.kind
    proof = Origin(
        None, None, index, (Step(site, "inner_" + alt.source, alt.cls), Step(site, action, name))
    )
    engine.transfers.record(d.host, d.statement, member, Receiver(alt.cls, None), proof, action)
    count["conditional"] += 1
    count[alt.source] += 1


def _class_key(key):
    if type(key) is not tuple or len(key) != 2:
        return False
    q, span = key
    if type(q) is not str or q != family.norm(q) or NESTED not in q:
        return False
    return permitted(q, family._public) and family._valid_key(("nested", span))


def _directions(selected, count):
    if type(selected) is not dict or len(selected) > 4096:
        count["invalid_payload"] += 1
        return {}
    valid = {}
    for key, picks in selected.items():
        if not _class_key(key) or type(picks) is not tuple or len(picks) > 32:
            count["invalid_payload"] += 1
            continue
        if not all(family._valid_symbol(c) and c == family.norm(c) for c in picks):
            count["invalid_payload"] += 1
            continue
        if len(picks) != len(set(picks)):
            count["duplicate"] += 1
            continue
        valid[key] = set(picks)
    return valid


def _take(arm, opts):
    if arm == "all":
        return opts
    if arm == "first":
        return opts[:1]
    if arm == "narrow":
        return tuple(o for o in opts if o.source != "menu")
    return tuple(
        o for o in opts if o.source in ("native", "lexical", "inherited", "constructor", "label")
    )


def _publish(engine, menus, *, arm="source", selected=None):
    count = Counter()
    requests = _directions(selected, count) if arm == "chosen" else {}
    if arm not in ("source", "narrow", "first", "all", "chosen"):
        raise ValueError("Unknown inner policy")
    if arm != "chosen" and selected is not None:
        raise ValueError("Unexpected inner choices")
    previous = len(engine.table.events)
    if not engine.table.stop:
        for idx, (d, choices) in enumerate(menus):
            if arm == "chosen":
                selected_here = requests.pop(d.key, set())
                take = tuple(a for a in choices if family.norm(a.cls) in selected_here)
                count["foreign_class"] += len(selected_here) - len(take)
            else:
                take = _take(arm, choices)
            for a in take:
                count["selected"] += 1
                _emit(engine, d, a, idx if arm == "chosen" else None, count)
    count["foreign_site"] += len(requests)
    count["emitted"] = len(engine.table.events) - previous
    return count


def release(engine, *, arm="source", selected=None, allow=None):
    """Public admission always reconstructs the chosen domain using the current signed world."""
    begin = process_time_ns()
    permitted_name = family._public if allow is None else lambda q: family._public(q) and allow(q)
    route = Routes(engine, permitted_name)
    result = _publish(engine, route.menus(), arm=arm, selected=selected)
    result.update(route.count)
    result["cpu_ns"] = process_time_ns() - begin
    engine.table.count.update({"inner_" + k: v for k, v in result.items()})
    return result
