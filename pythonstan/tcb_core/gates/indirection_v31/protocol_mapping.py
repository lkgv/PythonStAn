"""Implicit user-key operations on a physically allocated dictionary.

This is a may-effect of a hashing operation. The receiver of the outer
operation and the object whose hash is taken are different. A receipt
never proves that a dictionary matched a key, or that any lookup returned.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from types import MappingProxyType

from pythonstan.tcb_core import ir_nodes as ir, ir_ops as ops
from pythonstan.tcb_core.gates import witness_protocol_v31 as proto
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, require
from pythonstan.tcb_core.gates.witness_table_v31 import var

TYPES = frozenset({"collections.defaultdict", "collections.Counter", "collections.OrderedDict"})
METHODS = MappingProxyType(
    {
        "get": (1, 2),
        "pop": (1, 2),
        "setdefault": (1, 2),
        "__getitem__": (1, 1),
        "__contains__": (1, 1),
        "__delitem__": (1, 1),
        "__setitem__": (2, 2),
    }
)


@dataclass(frozen=True, slots=True)
class Container:
    name: str
    steps: tuple
    uses: tuple
    method: str | None


class Dictionaries:
    def __init__(self, roots):
        self.roots = roots
        self.w = roots.w
        self.stores = defaultdict(list)
        for u, st in self.w.layout.values():
            if isinstance(st, ir.IRStoreAttr):
                self.stores[u.scope_id, st.base_var, st.attr_name].append(st)

    def _origin(self, u, st):
        if isinstance(st, ir.IRAllocObj):
            require(st.alloc_kind == "dict" and self.roots.expression(u, st, ast.Dict), "literal")
            return "builtins.dict"
        require(isinstance(st, ir.IRCallStmt), "allocation")
        node = self.roots.expression(u, st, ast.Call)
        require(node, "constructor")
        name = node.func
        mod = u.module_qualname
        if isinstance(name, ast.Name):
            raw = name.id
            require(raw == st.func_var, "name")
            if raw == "dict" and proto._pristine(self.w, u, raw):
                return "builtins.dict"
            full = self.w.lens.imports.get(mod, {}).get(raw)
        elif isinstance(name, ast.Attribute) and isinstance(name.value, ast.Name):
            load = self.w.single(u, st.func_var)
            raw = name.value.id
            require(
                isinstance(load, ir.IRLoadAttr)
                and load.base_var == raw
                and _span(load) == _span(name)
                and load.attr_name == name.attr
                and precedes(u, load, st),
                "attribute",
            )
            full = self.w.lens.imports.get(mod, {}).get(raw, "") + "." + name.attr
        else:
            raise Refused("constructed")
        require(
            raw not in u.local_vars and raw not in u.free_vars and full in TYPES, "not_dictionary"
        )
        return full

    def _unpack(self, u, st, copy):
        require(isinstance(copy, ir.IRCopyVar) and copy.source == st.target, "copy-out")
        slot = self.w.single(u, st.index_var)
        bridge = self.w.single(u, st.base_var)
        require(isinstance(slot, ir.IRAssignConst) and type(slot.lit_val) is int, "index")
        require(
            isinstance(bridge, ir.IRCallStmt)
            and bridge.func_var == "$opaque_unpack"
            and len(bridge.pos_args) == 1
            and not bridge.pos_args[0][1]
            and not bridge.kw_args,
            "unpack",
        )
        shape = self.w.single(u, bridge.pos_args[0][0])
        require(isinstance(shape, ir.IRAllocObj) and shape.alloc_kind in ("tuple", "list"), "shape")
        left = self.roots.expression(u, st, (ast.Tuple, ast.List))
        right = self.roots.expression(u, shape, (ast.Tuple, ast.List))
        require(
            left
            and right
            and isinstance(left.ctx, ast.Store)
            and isinstance(right.ctx, ast.Load)
            and len(left.elts) == len(right.elts) == len(shape.elem_vars)
            and not any(isinstance(c, ast.Starred) for c in [*left.elts, *right.elts]),
            "literal-shape",
        )
        i = slot.lit_val
        require(
            0 <= i < len(left.elts)
            and isinstance(left.elts[i], ast.Name)
            and left.elts[i].id == copy.target
            and _span(left.elts[i]) == _span(copy),
            "variable",
        )
        require(
            precedes(u, shape, bridge) and precedes(u, bridge, st) and precedes(u, slot, st),
            "position",
        )
        value = self.w.single(u, shape.elem_vars[i])
        require(value and _span(value) == _span(right.elts[i]), "source")
        return (
            shape.elem_vars[i],
            shape,
            [
                ("tuple-index", st.stmt_id, str(i)),
                ("unpack", bridge.stmt_id, str(i)),
                ("pack", shape.stmt_id, str(i)),
            ],
        )

    def _source(self, u, raw, at):
        steps = []
        uses = []
        w = self.w
        field = False
        for _ in range(7):
            owner = self.roots.bodies.source_owner(u, raw)
            if owner is not None and owner is not u:
                capture = self.roots.bodies.entries.get(u.scope_id)
                require(capture and raw in u.free_vars, "capture")
                steps.append(("dictionary-captured", capture.stmt_id, raw))
                u, at = owner, None
            uses.append(var(u.scope_id, raw))
            st = w.single(u, raw)
            require(
                st
                and st.stmt_id not in u.compiler_only_dispatch_ids
                and (at is None or precedes(u, st, at)),
                "source",
            )
            if isinstance(st, ir.IRCopyVar):
                steps.append(("dictionary-copy", st.stmt_id, "copy"))
                raw, at = st.source, st
                continue
            if isinstance(st, ir.IRLoadSubscr):
                raw, at, extra = self._unpack(u, st, at)
                steps.extend(extra)
                continue
            if isinstance(st, ir.IRLoadAttr) and not field:
                h = self.roots.header(u)
                require(h and h[0] == st.base_var, "field")
                node = self.roots.expression(u, st, ast.Attribute)
                require(
                    node
                    and isinstance(node.value, ast.Name)
                    and node.value.id == st.base_var
                    and node.attr == st.attr_name
                    and isinstance(node.ctx, ast.Load),
                    "load",
                )
                init = self.roots.chain.member(h[1], "__init__")
                require(init and init.binding == "method", "initializer")
                ancestor = self.roots.header(init.scope)
                require(
                    ancestor and ancestor[1] in self.roots.chain.local_order(h[1]),
                    "initializer_owner",
                )
                stores = self.stores.get((init.scope.scope_id, ancestor[0], st.attr_name), ())
                require(len(stores) == 1, "stores")
                store = stores[0]
                dst = self.roots.expression(init.scope, store, ast.Attribute)
                require(
                    dst
                    and isinstance(dst.ctx, ast.Store)
                    and dst.attr == st.attr_name
                    and isinstance(dst.value, ast.Name)
                    and dst.value.id == ancestor[0],
                    "store",
                )
                require(store.stmt_id not in init.scope.compiler_only_dispatch_ids, "store_id")
                if u is init.scope:
                    require(precedes(u, store, st), "read_before_init")
                steps.extend(
                    [
                        ("dictionary-read", st.stmt_id, st.attr_name),
                        ("dictionary-assign", store.stmt_id, store.attr_name),
                    ]
                )
                field = True
                u, raw, at = init.scope, store.value_var, store
                continue
            name = self._origin(u, st)
            steps.append(("dictionary", st.stmt_id, name))
            return name, tuple(reversed(steps)), tuple(uses)
        raise Refused("depth")

    def find(self, u, st):
        method = None
        if isinstance(st, (ir.IRLoadSubscr, ir.IRStoreSubscr)):
            raw, key = st.base_var, st.index_var
            node = self.roots.expression(u, st, ast.Subscript)
            require(node and not isinstance(node.slice, ast.Slice), "index")
            at = st
        elif isinstance(st, ops.IRBinOp) and st.op.name in ("IN", "NOT_IN"):
            raw, key = st.right_var, st.left_var
            n = self.roots.expression(u, st, ast.Compare)
            require(
                n and len(n.ops) == 1 and isinstance(n.ops[0], (ast.In, ast.NotIn)), "containment"
            )
            at = st
        elif isinstance(st, ir.IRCallStmt):
            load = self.w.single(u, st.func_var)
            require(isinstance(load, ir.IRLoadAttr) and load.attr_name in METHODS, "method")
            require(
                precedes(u, load, st) and load.stmt_id not in u.compiler_only_dispatch_ids,
                "attribute",
            )
            method = load.attr_name
            lo, hi = METHODS[method]
            require(
                not st.kw_args
                and lo <= len(st.pos_args) <= hi
                and not any(s for _, s in st.pos_args),
                "shape",
            )
            node = self.roots.expression(u, st, ast.Call)
            require(
                node
                and isinstance(node.func, ast.Attribute)
                and _span(node.func) == _span(load)
                and node.func.attr == method,
                "use",
            )
            raw, key = load.base_var, st.pos_args[0][0]
            at = load
        else:
            return
        name, steps, uses = self._source(u, raw, at)
        if method is not None:
            steps += (("mapping-api", at.stmt_id, method),)
        return key, Container(name, steps, uses, method)

    def __call__(self, u, st):
        try:
            return self.find(u, st)
        except Refused:
            return None
