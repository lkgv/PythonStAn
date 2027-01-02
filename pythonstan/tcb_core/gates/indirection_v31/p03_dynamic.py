"""Explicit dynamic-symbol patterns and factory return chaining."""

from __future__ import annotations

import ast
import re

from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    Ref,
    Token,
    _span,
    ir,
    qlast,
    trim,
)
from pythonstan.tcb_core.gates.indirection_v31.p03_tables import Tables, compatible, literal

_SEGMENT = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*$")
_LOADERS = frozenset(
    {
        "symbol_by_name",
        "import_string",
        "import_dotted_path",
        "load_object",
        "import_object",
    }
)
_STANDARD = frozenset({"pkgutil.resolve_name", "pydoc.locate"})
_DICTS = frozenset({"collections.OrderedDict", "collections.defaultdict", "collections.UserDict"})


def marked(atom):
    return any(
        p.operation in ("lookup", "symbol", "getattr-symbol", "module-attribute") for p in atom.path
    )


class Dynamic(Tables):
    def _method(self, u, st, src, env, d):
        tag = src.attr_name
        single = {
            "copy",
            "get",
            "pop",
            "setdefault",
            "__getitem__",
            "replace",
            "lower",
            "upper",
            "casefold",
            "partition",
            "rpartition",
            "split",
            "rsplit",
        }
        if tag not in single:
            return
        for obj in self.read(u, src.base_var, env, src.stmt_id, d - 1):
            if obj.kind == "table":
                if tag == "copy" and not st.pos_args and not st.kw_args:
                    yield self.table(u, st, env, "copy").via(obj)
                if (
                    tag not in ("get", "pop", "setdefault", "__getitem__")
                    or st.kw_args
                    or len(st.pos_args) not in (1, 2)
                    or any(s for _, s in st.pos_args)
                ):
                    continue
                if tag == "__getitem__" and len(st.pos_args) != 1:
                    continue
                keys = self.read(u, st.pos_args[0][0], env, st.stmt_id, d - 1)
                found = False
                for v in self.select(obj, keys, u, st, env, d - 1):
                    found = True
                    if tag == "pop":
                        v = v.uncertain("destructive-update")
                    if obj.data.cls and self.member(obj.data.cls, tag):
                        v = v.uncertain("custom-mapping-read")
                    yield v
                if len(st.pos_args) == 2 and (
                    not found or len(keys) != 1 or literal(keys[0]) is None
                ):
                    for fallback in self.read(u, st.pos_args[1][0], env, st.stmt_id, d - 1):
                        yield fallback.via(obj).hop(
                            "lookup",
                            st.stmt_id,
                            obj.name + "[default]",
                            "mapping-fallback",
                        )
            if obj.kind != "str" or st.kw_args:
                continue
            if tag in ("lower", "upper", "casefold") and not st.pos_args:
                yield (
                    Token("str", getattr(obj.name, tag)())
                    .via(obj)
                    .hop("normalize-key", st.stmt_id, tag)
                )
            if tag == "replace" and len(st.pos_args) == 2 and not any(x[1] for x in st.pos_args):
                args = [self.read(u, key, env, st.stmt_id, d - 1) for key, _ in st.pos_args]
                if (
                    any(len(a) != 1 or a[0].kind != "str" or len(a[0].name) > 4 for a in args)
                    or not args[0][0].name
                ):
                    continue
                old, new = (entry[0] for entry in args)
                text = obj.name.replace(old.name, new.name)
                if len(text) <= 400:
                    yield (
                        Token("str", text).via(obj, old, new).hop("normalize-key", st.stmt_id, tag)
                    )
            if (
                tag in ("partition", "rpartition", "split", "rsplit")
                and len(st.pos_args) in (1, 2)
                and not any(s for _, s in st.pos_args)
            ):
                seps = self.read(u, st.pos_args[0][0], env, st.stmt_id, d - 1)
                if len(seps) != 1 or seps[0].kind != "str" or seps[0].name not in (":", "."):
                    continue
                sep = seps[0].name
                if not _SEGMENT.fullmatch(obj.name.replace(":", ".")):
                    continue
                if len(st.pos_args) == 2:
                    limit = self.read(u, st.pos_args[1][0], env, st.stmt_id, d - 1)
                    if (
                        len(limit) != 1
                        or limit[0].kind != "int"
                        or limit[0].name != "1"
                        or tag.endswith("partition")
                    ):
                        continue
                    values = getattr(obj.name, tag)(sep, 1)
                else:
                    values = getattr(obj.name, tag)(sep)
                if len(values) > 12:
                    continue
                atoms = tuple(Token("str", v) for v in values)
                yield (
                    Token("sequence", str(st.stmt_id), data=(atoms, ()))
                    .via(obj)
                    .hop("split", st.stmt_id, obj.name)
                )

    def _getattr(self, u, st, env, d):
        if st.kw_args or len(st.pos_args) not in (2, 3) or any(s for _, s in st.pos_args):
            return
        bases = self.read(u, st.pos_args[0][0], env, st.stmt_id, d - 1)
        names = self.read(u, st.pos_args[1][0], env, st.stmt_id, d - 1)
        for obj in bases:
            if obj.kind != "module" and not (obj.kind == "class" and marked(obj)):
                continue
            for name in names:
                if (
                    name.kind != "str"
                    or not name.name.isidentifier()
                    or name.name.startswith("__")
                    or not compatible(obj, name)
                ):
                    continue
                for v in self.attribute(obj, name.name, u, st, env, d - 1):
                    if v.kind in ("class", "fn", "object", "table"):
                        yield v.via(name).hop(
                            "getattr-symbol", st.stmt_id, obj.name + "." + name.name
                        )

    def _module_import(self, u, st, env, d, handler):
        if not st.pos_args or any(star for _, star in st.pos_args):
            return
        if handler.name == "importlib.import_module" and (
            len(st.pos_args) + len(st.kw_args) > 2 or any(k != "package" for k, _ in st.kw_args)
        ):
            return
        if handler.name == "__import__" and (
            len(st.pos_args) > 5
            or any(k not in ("globals", "locals", "fromlist", "level") for k, _ in st.kw_args)
        ):
            return
        if handler.name == "__import__":
            names = ("name", "globals", "locals", "fromlist", "level")[: len(st.pos_args)]
            if any(k in names for k, _ in st.kw_args):
                return
            level = st.pos_args[4][0] if len(st.pos_args) == 5 else dict(st.kw_args).get("level")
            if level is not None:
                values = self.read(u, level, env, st.stmt_id, d - 1)
                if len(values) != 1 or literal(values[0]) != ("int", "0"):
                    return
        strings = self.read(u, st.pos_args[0][0], env, st.stmt_id, d - 1)
        for value in strings:
            if value.kind != "str" or not _SEGMENT.fullmatch(value.name):
                continue
            spelling = value.name
            if handler.name == "__import__" and "." in spelling:
                raw = (
                    st.pos_args[3][0] if len(st.pos_args) >= 4 else dict(st.kw_args).get("fromlist")
                )
                if raw is None:
                    spelling = spelling.partition(".")[0]
                else:
                    source = self.defined(u, raw)
                    if not isinstance(source, ir.IRAllocObj) or source.alloc_kind not in (
                        "list",
                        "tuple",
                    ):
                        continue
                    if not source.elem_vars:
                        spelling = spelling.partition(".")[0]
            mod = self.module(spelling)
            if mod:
                yield (
                    Token("module", mod).via(handler, value).hop("import-module", st.stmt_id, mod)
                )

    def symbol(self, token, u, st, d, handler):
        if token.kind != "str":
            return
        text = token.name
        if text.count(":") == 1:
            if handler.name == "pydoc.locate" or qlast(handler.name) in (
                "import_dotted_path",
                "import_string",
            ):
                return
            mod, trail = text.split(":")
        elif ":" not in text:
            mod, _, trail = text.rpartition(".")
        else:
            return
        if not _SEGMENT.fullmatch(mod) or not _SEGMENT.fullmatch(trail):
            return
        name = self.module(mod)
        if not name or self.mods[name].module_qualname in self.wild:
            return
        parts = trail.split(".")
        if len(parts) > 4 or any(p.startswith("__") for p in parts):
            return
        current = (
            Token("module", name).via(handler, token).hop("import-module", st.stmt_id, name),
        )
        for key in parts:
            current = trim(
                (v for owner in current for v in self.attribute(owner, key, u, st, (), d - 1)),
                self.stats,
            )
        gap = ("external-loader",) if handler.name not in _STANDARD else ()
        for result in current:
            if result.kind in ("class", "fn", "object"):
                yield result.hop("symbol", st.stmt_id, mod + "." + trail, *gap)

    def loader(self, u, st, env, d, handler):
        if not st.pos_args or any(s for _, s in st.pos_args):
            return
        by_name = qlast(handler.name) == "symbol_by_name"
        if len(st.pos_args) > (2 if by_name else 1):
            return
        if st.kw_args and (
            not by_name
            or len(st.kw_args) > 1
            or len(st.pos_args) > 1
            or st.kw_args[0][0] != "aliases"
        ):
            return
        raw = st.pos_args[0][0]
        keys = self.read(u, raw, env, st.stmt_id, d - 1)
        alias = st.pos_args[1][0] if len(st.pos_args) > 1 else dict(st.kw_args).get("aliases")
        if alias:
            for obj in self.read(u, alias, env, st.stmt_id, d - 1):
                if obj.kind == "table":
                    for choice in self.select(obj, keys, u, st, env, d - 1):
                        yield from self.symbol(choice, u, st, d - 1, handler)
        for key in keys:
            yield from self.symbol(key, u, st, d - 1, handler)

    def _invoke(self, u, st, t, env, d):
        site = st.stmt_id
        if t.kind == "class":
            c = t.name
            plan = self.constructor(u, st, t)
            if not plan:
                return
            _, _, gaps = plan
            if self.isdict(c):
                value = self.table(u, st, env, "subclass", cls=c)
            else:
                value = Token("object", c, data=site)
            yield value.via(t).hop("construct", site, c, *gaps)
        elif t.kind == "fn":
            route = self.frame(u, st, t, env)
            if not route:
                return
            fn, bound = route
            for x in self.returned(fn, bound, d - 1):
                # A registry may contain a factory function. Follow its own
                # constructed result, never a bare formal callback or an
                # unrelated scalar returned by a selected object's method.
                if marked(t) and not marked(x):
                    last = max(
                        i
                        for i, p in enumerate(t.path)
                        if p.operation in ("lookup", "symbol", "getattr-symbol", "module-attribute")
                    )
                    if any(p.operation == "member" for p in t.path[last + 1 :]):
                        continue
                    if x.kind not in ("class", "object") or not any(
                        p.operation in ("construct", "class") for p in x.path
                    ):
                        continue
                    if any(p.operation in ("actual", "incoming") for p in x.path):
                        continue
                yield x.via(t).hop("invoke", site, fn.qualname)
        elif t.kind in ("external", "builtin"):
            if t.name == "getattr" and t.kind == "builtin":
                yield from self._getattr(u, st, env, d)
            elif t.name in {"importlib.import_module", "__import__"}:
                yield from self._module_import(u, st, env, d, t)
            elif t.kind == "external" and (qlast(t.name) in _LOADERS or t.name in _STANDARD):
                yield from self.loader(u, st, env, d, t)
            elif t.name == "dict" or t.name in _DICTS:
                if not any(s for _, s in st.pos_args) and len(st.pos_args) <= 1:
                    yield self.table(u, st, env, "dict").via(t)
            elif t.name == "types.MappingProxyType" and len(st.pos_args) == 1 and not st.kw_args:
                raw, star = st.pos_args[0]
                source = self.defined(u, raw)
                origin = self.call(u, st)
                if (
                    not star
                    and origin
                    and len(origin.args) == 1
                    and isinstance(origin.args[0], ast.Dict)
                    and raw.startswith("$")
                    and isinstance(source, ir.IRAllocObj)
                    and source.alloc_kind == "dict"
                    and self.uses[u.scope_id, raw] == [st]
                ):
                    yield (
                        self.table(u, st, env, "proxy").via(t).hop("read-only-proxy", site, t.name)
                    )

    def compute(self, u, st, env, d):
        if d < 0:
            return
        i = st.stmt_id
        if st.func_var == "$opaque_BoolOp":
            # A string alias may use a literal fallback, such as
            # name or handler.__name__. Require the compiler's matching AST.
            terms = self.bool_spans.get((u.module_qualname, _span(st)), ())
            if len(terms) != 1 or len(st.pos_args) != len(terms[0].values) or st.kw_args:
                return
            node = terms[0]
            if len(st.pos_args) > 6 or any(star for _, star in st.pos_args):
                return
            receipt = Token("receipt", "guard")
            for pos, (key, _) in enumerate(st.pos_args):
                values = self.read(u, key, env, i, d - 1)
                if len(values) != 1:
                    return
                value = values[0]
                mode = "or" if isinstance(node.op, ast.Or) else "and"
                if pos == len(st.pos_args) - 1:
                    yield value.via(receipt).hop("key-default", i, mode)
                    return
                constant = literal(value)
                if constant is None:
                    return
                truth = (
                    bool(constant[1])
                    if constant[0] == "str"
                    else constant[0] == "int" and constant[1] != "0"
                )
                if truth == (mode == "or"):
                    yield value.via(receipt).hop("key-default", i, mode)
                    return
                receipt = receipt.via(value)
            return
        if st.func_var == "$opaque_unpack":
            if len(st.pos_args) == 1:
                for t in self.read(u, st.pos_args[0][0], env, i, d - 1):
                    if t.kind == "sequence":
                        yield t
            return
        src = self.defined(u, st.func_var)
        if isinstance(src, ir.IRLoadAttr):
            yield from self._method(u, st, src, env, d)
        for token in self.read(u, st.func_var, env, i, d - 1):
            yield from self._invoke(u, st, token, env, d)

    def index_literals(self):
        for u, op in self.calls:
            if not op.pos_args and not op.kw_args:
                continue
            args = (*[n for n, _ in op.pos_args], *[n for _, n in op.kw_args])
            found = {}
            for key in args:
                w = self.defined(u, key)
                if (
                    isinstance(w, ir.IRAssignConst)
                    and type(w.lit_val) is str
                    and len(w.lit_val) < 300
                ):
                    found[key] = Ref(u.scope_id, key, op.stmt_id)
                elif key in self._params[u.scope_id] and not self.writes.get((u.scope_id, key)):
                    default = self.literal_default(u, key, 12)
                    if default:
                        found[key] = default
            if not found:
                continue
            for t in self.read(u, op.func_var, (), op.stmt_id, 5):
                if t.kind != "fn" or marked(t):
                    continue
                result = self.frame(u, op, t, ())
                if not result:
                    continue
                fn, frames = result
                for param, ref in frames[-1].actuals:
                    if (
                        isinstance(ref, Ref)
                        and ref.uid == u.scope_id
                        and ref.name in found
                        and ref.before == op.stmt_id
                    ):
                        receipt = t.hop("caller-bind", op.stmt_id, fn.qualname)
                        for actual in self.resolve(found[ref.name], (), 12):
                            if actual.kind == "str":
                                self.literal_calls[fn.scope_id, param].append(
                                    (frames[-1], actual.via(receipt))
                                )
        self.clear()
