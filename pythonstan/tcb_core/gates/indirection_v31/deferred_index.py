"""Unique IR names, explicit imports and runtime C3 for deferred construction."""

from __future__ import annotations

import ast
from collections import defaultdict
from typing import NamedTuple

from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import Failure, need, receipt
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Source,
    Token,
    _span,
    ids_of,
    ir,
    unique,
)

BUILTINS = frozenset(
    {"dict", "tuple", "list", "object", "super", "classmethod", "staticmethod", "type"}
)


class Order(NamedTuple):
    names: tuple
    proof: Token


class Method(NamedTuple):
    owner: str
    label: str
    fn: object
    binding: str
    proof: Token


def merge_c3(lines):
    """Merge parent orders and the declared left-to-right base list."""
    todo = [list(x) for x in lines if x]
    result = []
    while todo:
        choice = next(
            (row[0] for row in todo if all(row[0] not in other[1:] for other in todo)), None
        )
        need(choice and choice not in result, "inconsistent_c3")
        result.append(choice)
        for row in todo:
            if row[0] == choice:
                row.pop(0)
        todo = [row for row in todo if row]
    return tuple(result)


class Index(Source):
    def __init__(self, w):
        super().__init__(w)
        self.params = {
            u.scope_id: frozenset(z for z in ids_of(u.param_sig) if z) for u in self.known.values()
        }
        self.module_names = defaultdict(list)
        self.star = defaultdict(list)
        self.classes = {
            name: u
            for name, u in self.known.items()
            if u.kind is ir.ScopeKind.CLASS and name in self.lens.classes
        }
        self.cache = {}
        self.active = set()
        self.mro = {}
        self.methods = {}
        self.declaration = {}
        self.dict_spans = defaultdict(list)
        self.controlled = set()
        for n, u in self.mods.items():
            self.module_names[n.removeprefix("src.")].append(u)
            for op in u.stmts:
                if isinstance(op, ir.IRImportStmt) and op.imported_symbol == "*":
                    self.star[n].append(op)
        for uid, op in self.defs.items():
            u = self.w.units[uid]
            if self.known.get(u.qualname) is u:
                self.declaration[u.qualname] = op
        for mod, tree in self.lens.modules.items():
            for node in ast.walk(tree):
                if isinstance(node, (ast.Dict, ast.Tuple, ast.List)):
                    self.dict_spans[mod, _span(node)].append(node)
        for u in self.known.values():
            if any(isinstance(op, ir.IRJumpCond) for op in u.stmts):
                self.controlled.add(u.scope_id)

    def owner(self, u):
        return self.w.units.get(u.parent_scope_id) if u else None

    def module(self, q):
        unit = unique(self.module_names.get(q.removeprefix("src."), ()))
        return unit if unit and self.known.get(unit.qualname) is unit else None

    def scope(self, u, raw):
        if not u or not raw:
            return None
        if raw in u.free_vars:
            p = self.owner(u)
            while p:
                if raw in p.local_vars or raw in self.params.get(p.scope_id, ()):
                    return p
                p = self.owner(p)
            return None
        if raw in self.params.get(u.scope_id, ()) or raw in u.local_vars:
            return u
        if u.kind is not ir.ScopeKind.MODULE and raw in u.global_vars:
            return self.mods.get(u.module_qualname)
        return u

    def relative(self, u, imp):
        base = imp.module_qualname
        if imp.relative_level:
            words = u.module_qualname.split(".")
            skip = imp.relative_level - int(u.module_qualname in self.lens.packages)
            if skip < 0 or skip >= len(words):
                return None
            base = ".".join(words[: len(words) - skip] + ([base] if base else []))
        return base

    def module_attr(self, module, key, d):
        if d <= 0 or module.qualname not in self.known:
            return None
        if self.writes.get((module.scope_id, key)) or module.qualname in self.star:
            return self.symbol(module, key, None, d - 1)
        child = self.module(module.qualname + "." + key)
        if child:
            return Token("module", child.qualname)
        return None

    def imported(self, u, op, d):
        base = self.relative(u, op)
        if not base or op.imported_symbol == "*":
            return None
        if not op.imported_symbol and op.target_var == base.partition(".")[0]:
            base = op.target_var
        m = self.module(base)
        if op.imported_symbol:
            if not m:
                child = self.module(base + "." + op.imported_symbol)
                value = Token("module", child.qualname) if child else None
            else:
                value = self.module_attr(m, op.imported_symbol, d - 1)
        else:
            value = Token("module", m.qualname) if m else None
        if value:
            return value.hop(
                "import",
                op.stmt_id,
                base + ("." + op.imported_symbol if op.imported_symbol else ""),
            )
        return None

    def star_source(self, u, key, d):
        values = []
        for op in self.star.get(u.qualname, ()):
            base = self.relative(u, op)
            origin = self.module(base) if base else None
            if not origin or origin.qualname in self.star:
                return None
            declared = origin.exported_all
            public = not key.startswith("_") if declared is None else key in declared
            if not public or not self.writes.get((origin.scope_id, key)):
                continue
            candidate = self.symbol(origin, key, None, d - 1)
            if not candidate:
                return None
            values.append(
                candidate.hop(
                    "wildcard-export", op.stmt_id, origin.qualname + "." + key, "module-export"
                )
            )
        return unique(values)

    def symbol(self, u, raw, before=None, d=22):
        if not u or not raw or d <= 0:
            return None
        host = self.scope(u, raw)
        if not host or self.known.get(host.qualname) is not host:
            return None
        if host is not u:
            before = None
        tag = (host.scope_id, raw, before)
        if tag in self.active:
            return None
        if (tag, d) in self.cache:
            return self.cache[tag, d]
        self.active.add(tag)
        try:
            value = self._symbol(host, raw, before, d)
        finally:
            self.active.remove(tag)
        if len(self.cache) < 120000:
            self.cache[tag, d] = value
        return value

    def _symbol(self, u, raw, before, d):
        if raw in self.params[u.scope_id] or (u.module_qualname, raw) in self.unstable:
            return None
        rows = self.writes.get((u.scope_id, raw), ())
        if not rows:
            if u.kind is ir.ScopeKind.MODULE:
                if u.qualname in self.star:
                    return self.star_source(u, raw, d)
                if raw in BUILTINS:
                    return Token("builtin", raw)
            return None
        if len(rows) != 1:
            return None
        op = rows[0]
        if before is not None and self.pos[op.stmt_id] >= self.pos[before]:
            return None
        if u.kind is ir.ScopeKind.MODULE and u.qualname in self.star:
            # A late wildcard can replace an explicit declaration.
            if any(self.pos[imp.stmt_id] > self.pos[op.stmt_id] for imp in self.star[u.qualname]):
                return None
        if isinstance(op, (ir.IRClassDef, ir.IRFuncDef)):
            child = self.w.units.get(op.child_scope_id)
            if not child or self.known.get(child.qualname) is not child or op.decorator_vars:
                return None
            kind = "class" if isinstance(op, ir.IRClassDef) else "function"
            if kind == "class" and child.qualname not in self.classes:
                return None
            return Token(kind, child.qualname).hop("declaration", op.stmt_id, child.qualname)
        if isinstance(op, ir.IRImportStmt):
            return self.imported(u, op, d - 1)
        if isinstance(op, ir.IRCopyVar) and not op.may_read_unbound:
            obj = self.symbol(u, op.source, op.stmt_id, d - 1)
            return obj.hop("alias", op.stmt_id, u.qualname + "." + raw) if obj else None
        if isinstance(op, ir.IRLoadAttr):
            obj = self.symbol(u, op.base_var, op.stmt_id, d - 1)
            if not obj:
                return None
            if obj.kind == "module":
                res = self.module_attr(self.mods[obj.name], op.attr_name, d - 1)
                if res:
                    return res.via(obj).hop("qualified", op.stmt_id, obj.name + "." + op.attr_name)
            if obj.kind == "class":
                member = self.member(obj.name, op.attr_name)
                if member and member.binding in ("classmethod", "staticmethod"):
                    receiver = obj if member.binding == "classmethod" else None
                    return (
                        Token("function", member.fn.qualname, data=receiver)
                        .via(obj, member.proof)
                        .hop("factory-member", op.stmt_id, member.fn.qualname)
                    )
        return None

    def order(self, c, stack=()):
        if c in self.mro:
            result = self.mro[c]
            need(result, "unknown_c3")
            return result
        need(c not in stack and len(stack) < 24 and c in self.classes, "unknown_c3")
        try:
            unit = self.classes[c]
            owner = self.owner(unit)
            decl = self.declaration.get(c)
            node = self.lens.classes[c]
            need(
                owner
                and isinstance(decl, ir.IRClassDef)
                and not decl.metaclass_var
                and not decl.keyword_vars
                and not decl.decorator_vars
                and not node.keywords
                and not node.decorator_list,
                "custom_class_protocol",
            )
            need(
                self.defined(owner, decl.target_var) is decl
                and len(decl.base_vars) == len(node.bases),
                "ambiguous_class",
            )
            value = receipt("declaration", decl.stmt_id, c)
            bases = []
            parents = []
            for expr, raw in zip(node.bases, decl.base_vars, strict=True):
                need(isinstance(expr, (ast.Name, ast.Attribute)), "unknown_base_expression")
                link = self.symbol(owner, raw, decl.stmt_id)
                need(link and link.kind in ("class", "builtin"), "unknown_base")
                if link.kind == "builtin":
                    need(link.name == "object", "external_base")
                    key = "builtins.object"
                    parent = Order((key,), Token("proof", key))
                else:
                    key = link.name
                    parent = self.order(key, (*stack, c))
                need(key not in bases, "duplicate_base")
                bases.append(key)
                parents.append(parent.names)
                value = value.via(link, parent.proof).hop("base", decl.stmt_id, key)
            if not bases:
                bases = ["builtins.object"]
            names = (c, *merge_c3((*parents, tuple(bases))))
            need(len(names) <= 32 and names[-1] == "builtins.object", "c3_bound")
            if self.w.lineage_ok(c):
                need(tuple(self.w.order(c)) == names[:-1], "mro_disagreement")
            result = Order(names, value.hop("receiver-c3", decl.stmt_id, c))
        except Failure:
            self.mro[c] = None
            raise
        self.mro[c] = result
        return result

    def member(self, cls, label, *, after=None):
        key = (cls, label, after)
        if key in self.methods:
            return self.methods[key]
        order = self.order(cls)
        start = 0
        if after:
            need(after in order.names, "foreign_super")
            start = order.names.index(after) + 1
        for name in order.names[start:]:
            if name == "builtins.object":
                break
            if label not in self.w.index.writes.get(name, ()):
                continue
            entry = self.w.index.direct(name, label)
            need(
                entry and entry.binding in ("method", "classmethod", "staticmethod"),
                "shadowed_member",
            )
            fn = entry.target
            need(
                self.known.get(fn.qualname) is fn
                and fn.parent_scope_id == self.classes[name].scope_id,
                "ambiguous_member",
            )
            op = self.declaration.get(fn.qualname)
            need(
                isinstance(op, ir.IRFuncDef)
                and op.target_var == label
                and not op.is_async
                and not op.is_generator,
                "unverified_member",
            )
            proof = order.proof.hop("method", op.stmt_id, fn.qualname)
            if self.attrs.get(label) or label in self.attr_mutations or "*" in self.attr_mutations:
                proof = proof.uncertain("member-interference")
            hit = Method(name, label, fn, entry.binding, proof)
            self.methods[key] = hit
            return hit
        self.methods[key] = None
        return None

    def origin(self, u, raw, before=None, depth=8):
        """Follow only unique, dominating copies to a physical operand."""
        copies = []
        for _ in range(depth):
            op = self.defined(u, raw)
            if not op or before is not None and self.pos[op.stmt_id] >= self.pos[before]:
                return None, tuple(copies)
            if isinstance(op, ir.IRCopyVar) and not op.may_read_unbound:
                copies.append(op)
                raw = op.source
                before = op.stmt_id
            else:
                return op, tuple(copies)
        return None, tuple(copies)

    def returned_by(self, fn, op):
        hits = []
        for ret in self.returns.get(fn.scope_id, ()):
            source, _ = self.origin(fn, ret.value_var, ret.stmt_id)
            if source is op:
                hits.append(ret)
        return unique(hits)
