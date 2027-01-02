"""Installed methods whose decorator returns a captured local function.

Follow calls to the installed closure itself. A successful outer invocation
does not establish that the wrapper calls the function passed to it.
"""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from hashlib import sha256

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_family_v31 as family
from pythonstan.tcb_core.gates.indirection_v31 import forward_shape
from pythonstan.tcb_core.gates.indirection_v31.handoff import _one, _plain
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Candidate, Step
from pythonstan.tcb_core.gates.indirection_v31.variadic_use import _valid
from pythonstan.tcb_core.gates.ordered_property_v31 import precedes
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, require
from pythonstan.tcb_core.gates.witness_binding_v31 import arguments, bind
from pythonstan.tcb_core.gates.witness_lexical_v31 import Bodies
from pythonstan.tcb_core.gates.witness_routes_v31 import symbol
from pythonstan.tcb_core.gates.witness_table_v31 import var
from pythonstan.tcb_core.gates.witness_world_v31 import Member


def _body(fn):
    items = fn.body
    if (
        items
        and isinstance(items[0], ast.Expr)
        and isinstance(items[0].value, ast.Constant)
        and isinstance(items[0].value.value, str)
    ):
        items = items[1:]
    return items


def _applied(w, home, node):
    ops = w.binding.get((home.scope_id, node.name), ())
    require(len(ops) == 2, "rebound")
    decl = next((op for op in ops if isinstance(op, ir.IRFuncDef)), None)
    call = next((op for op in ops if isinstance(op, ir.IRCallStmt)), None)
    require(
        decl and call and len(node.decorator_list) == 1 and _span(decl) == _span(node),
        "declaration",
    )
    require(
        _span(call) == _span(node.decorator_list[0]) and decl.decorator_vars == (call.func_var,),
        "decorate",
    )
    require(
        call.pos_args == ((node.name, False),) and not call.kw_args and call.target == node.name,
        "application",
    )
    require(precedes(home, decl, call) and not (decl.is_async or decl.is_generator), "eager")
    return decl, call


def _metadata(w, home, module, wrapper, arg):
    node = _one(wrapper.decorator_list, "metadata")
    require(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Name)
        and node.args[0].id == arg
        and not node.keywords,
        "decorator",
    )
    decl, apply = _applied(w, home, wrapper)
    fn = w.single(home, apply.func_var)
    require(
        isinstance(fn, ir.IRCallStmt)
        and fn.func_var == node.func.id
        and _span(fn) == _span(node)
        and fn.pos_args == ((arg, False),)
        and not fn.kw_args
        and precedes(home, fn, decl),
        "wrap-application",
    )
    require(
        fn.func_var in home.global_vars and not w.binding.get((home.scope_id, fn.func_var)),
        "wrap-shadow",
    )
    op = w.single(module, fn.func_var)
    require(
        isinstance(op, ir.IRImportStmt) and not op.relative_level and op.imported_symbol == "wraps",
        "metadata-import",
    )
    # Both documented metadata decorators return the first wrapper argument.
    # A dependency may be replaced at runtime. Retain this as an open premise.
    name = op.module_qualname + "." + op.imported_symbol
    require(
        name in ("functools.wraps", "vine.utils.wraps")
        and op.module_qualname not in w.lens.modules,
        "foreign-decorator",
    )
    require(w.lens.imports.get(home.module_qualname, {}).get(fn.func_var) == name, "import")
    return (
        decl,
        apply,
        (
            Step("metadata", op.stmt_id, name),
            Step("wrapped", fn.stmt_id, arg),
            Step("annotate", apply.stmt_id, name),
        ),
    )


def _wrapper(w, bodies, home, fn, module):
    require(_plain(home, fn) and len(_body(fn)) == 2, "factory")
    wrapper, ret = _body(fn)
    arg = family._first(home)
    require(
        arg
        and isinstance(wrapper, ast.FunctionDef)
        and isinstance(ret, ast.Return)
        and isinstance(ret.value, ast.Name)
        and ret.value.id == wrapper.name,
        "return",
    )
    if wrapper.decorator_list:
        op, last, steps = _metadata(w, home, module, wrapper, arg)
    else:
        op = w.single(home, wrapper.name)
        require(
            isinstance(op, ir.IRFuncDef)
            and not op.is_generator
            and not op.is_async
            and not op.decorator_vars,
            "wrapper",
        )
        last = op
        steps = ()
    local = w.units[op.child_scope_id]
    require(local.param_sig and bodies.get(local) is wrapper, "lexical")
    require(
        arg in home.cell_vars
        and dict(home.cell_bindings)[arg] == dict(local.free_bindings).get(arg),
        "closure",
    )
    require(
        not w.binding.get((home.scope_id, arg)) and not w.binding.get((local.scope_id, arg)),
        "replaced",
    )
    back = _one(
        [x for x in home.stmts if isinstance(x, ir.IRReturnStmt) and _span(x) == _span(ret)], "link"
    )
    require(back.value_var == wrapper.name and precedes(home, last, back), "order")
    proof = (
        Step("capture", op.stmt_id, local.qualname),
        *steps,
        Step("return-wrapper", back.stmt_id, local.qualname),
    )
    return local, proof


def _factory(w, cls, name, copy):
    require(
        isinstance(copy, ir.IRCopyVar) and copy.source == name and not copy.may_read_unbound,
        "source",
    )
    require(
        not w.binding.get((cls.scope_id, name)) and name not in cls.local_vars | cls.free_vars,
        "shadow",
    )
    module = w.units[cls.parent_scope_id]
    require(module.kind == ir.ScopeKind.MODULE, "scope")
    definition = w.single(module, name)
    links = ()
    if isinstance(definition, ir.IRImportStmt):
        q = w.lens.imports.get(module.qualname, {}).get(name)
        require(
            q and q in w.lens.defs and definition.imported_symbol == q.rpartition(".")[2], "import"
        )
        links = (Step("decorator-import", definition.stmt_id, q),)
        module = _one(w.keys.get(q.rpartition(".")[0], ()), "imported-module")
        definition = w.single(module, q.rpartition(".")[2])
    require(isinstance(definition, ir.IRFuncDef) and not definition.decorator_vars, "definition")
    return module, w.units[definition.child_scope_id], definition, links


def _digest(node):
    return sha256(ast.dump(node).encode()).hexdigest()


class Scanner:
    def __init__(self, w):
        self.w = w
        self.stats = Counter()
        self.lineage = family.Lineage(w, lambda q: symbol(norm(q)))
        self.bodies = Bodies(w, None, family._public)
        self.installed = defaultdict(list)

    def _install(self, cls, node):
        w = self.w
        decorator = _one(node.decorator_list, "decorators")
        require(isinstance(decorator, ast.Name) and not node.name.startswith("__"), "decorator")
        decl, apply = _applied(w, cls, node)
        original = w.units[decl.child_scope_id]
        require(_valid(w, original) and w.lens.defs[original.qualname].node is node, "method")
        copy = w.single(cls, apply.func_var)
        mod, home, definition, links = _factory(w, cls, decorator.id, copy)
        require(_valid(w, home) and precedes(cls, copy, decl), "order")
        fn = w.lens.defs[home.qualname].node
        inner, proof = _wrapper(w, self.bodies, home, fn, mod)
        self.stats["native_binds"] += 1
        plan = bind(Member(home, "function", False), apply, None, arguments(apply), bound=False)
        require(plan and (node.name, family._first(home)) in plan[1], "rejected_arity")
        steps = (
            Step("declare-method", decl.stmt_id, original.qualname),
            Step("source-sha256", decl.stmt_id, _digest(node)),
            *links,
            Step("factory", definition.stmt_id, home.qualname),
            Step("source-sha256", definition.stmt_id, _digest(fn)),
            Step("apply", apply.stmt_id, home.qualname),
            *proof,
        )
        return inner, steps

    def index(self):
        for q, cls in sorted(self.w.classes.items()):
            if q not in self.w.lens.classes:
                continue
            order = self.lineage.local_order(q)
            if not order:
                continue
            for node in self.w.lens.classes[q].body:
                if not (isinstance(node, ast.FunctionDef) and node.decorator_list):
                    continue
                try:
                    inner, steps = self._install(cls, node)
                except Refused as exc:
                    self.stats["blocked_" + str(exc)] += 1
                    continue
                for ancestor in order:
                    self.installed[ancestor, node.name].append((q, inner, steps))
                self.stats["installed"] += 1

    def prove(self, site, expr, cls, inner, steps):
        u = site.host
        op = site.call
        member = Member(inner, "method", False)
        load = self.w.single(u, op.func_var)
        require(precedes(u, load, op) and not site.pivot, "direct")
        path = (*steps, Step("virtual-member", load.stmt_id, cls))
        if site.packed:
            shape = forward_shape.checked(self.w, site, member, expr, self.stats)
            require(not shape.steps, "pack-update")
            path += (Step("shape", op.stmt_id, str((shape.extra, shape.lower, shape.upper))),)
        else:
            self.stats["native_binds"] += 1
            require(bind(member, op, None, arguments(op)) is not None, "rejected_arity")
        return Candidate(
            u.qualname,
            inner.qualname,
            _span(op),
            op.stmt_id,
            "wrapped.method",
            "conditional",
            (*path, Step("bind", op.stmt_id, inner.qualname)),
            ("receiver-class", "host-entry", "wrapper-retained", "metadata", "member-not-replaced"),
        )

    def scan(self, focus=None):
        self.stats.clear()
        self.installed.clear()
        self.index()
        seen = {}
        for u in self.w.units.values():
            if not self.installed:
                break
            head = family._host(self.w, u)
            if not head:
                continue
            for op in u.stmts:
                if focus is not None and op.stmt_id not in focus:
                    continue
                site = family._site(self.w, u, op, head)
                if not site:
                    continue
                for cls, wrapper, proof in self.installed.get((site.owner, site.label), ()):
                    self.stats["searched"] += 1
                    try:
                        r = self.prove(site, head[2][_span(op)][0], cls, wrapper, proof)
                    except Refused as exc:
                        self.stats["blocked_" + str(exc)] += 1
                        continue
                    seen[r.path] = r
        self.stats["native_binds"] += self.stats["entry_binds"] + self.stats["exit_binds"]
        return tuple(seen.values())


def guard(engine, row):
    ev = engine.ev
    for step in row.path:
        owner, op = engine.world.layout[step.site]
        require(owner.module_qualname not in ev.polluted, "foreign")
        if step.operation == "virtual-member":
            key = var(owner.scope_id, op.base_var)
            if key in ev.known:
                require(
                    any(cls == step.symbol for _, _, cls, _ in ev.anchors.get(key, ())), "disjoint"
                )
        if step.operation == "apply":
            require(
                step.site not in ev.closed or (step.site, step.symbol) in ev.exact,
                "wrong-decorator",
            )
