"""Extra admission witnesses for configured symbolic references and operator.methodcaller."""

from __future__ import annotations

import ast

from pythonstan.frontend.config_cues_v31 import resolves
from pythonstan.frontend.semantic_index_v31 import dotted, members
from pythonstan.tcb_core.gates.calls_v31 import Verdict, admit, shape_matches


def configured(fn, cues):
    return any(resolves(c, fn.name) or bool(fn.owner and resolves(c, fn.owner)) for c in cues)


def _identity(node):
    if not isinstance(node, ast.FunctionDef) or node.decorator_list or len(node.body) != 2:
        return False
    inner, ret = node.body
    if not isinstance(inner, ast.FunctionDef) or inner.decorator_list or len(inner.body) != 2:
        return False
    if not isinstance(ret, ast.Return) or dotted(ret.value) != inner.name:
        return False
    if len(inner.args.args) != 1:
        return False
    name = inner.args.args[0].arg
    store, ret = inner.body
    return _registration(store, ret, name)


def _registration(store, ret, name):
    if not isinstance(store, ast.Assign) or len(store.targets) != 1:
        return False
    return (
        isinstance(store.targets[0], ast.Subscript)
        and dotted(store.value) == name
        and isinstance(ret, ast.Return)
        and dotted(ret.value) == name
    )


def _safe_form(fn, lens):
    nodes = fn.node.decorator_list
    if not nodes:
        return True
    if len(nodes) != 1:
        return False
    deco = nodes[0]
    if isinstance(deco, ast.Name) and deco.id in {"classmethod", "staticmethod"}:
        return bool(fn.owner)
    if fn.owner or not isinstance(deco, ast.Call):
        return False
    q = lens.resolve(fn.module, dotted(deco.func), lens.defs)
    return bool(q and _identity(lens.defs[q].node))


def _prior_call(host, placeholder, at):
    for st in members(host.node):
        if not isinstance(st, ast.Assign) or st.lineno >= at or not isinstance(st.value, ast.Call):
            continue
        if any(isinstance(t, ast.Name) and t.id == placeholder for t in st.targets):
            return st.value
    return None


def _indirect(site, fn, lens, cues):
    if not any(resolves(c, fn.name) for c in cues):
        return False
    if lens.resolve(site.host.module, site.requested, lens.defs):
        return False
    if lens.resolve(site.host.module, site.requested, lens.classes):
        return False
    prior = _prior_call(site.host, site.requested, site.node.lineno)
    if prior is None:
        return False
    if fn.owner and dotted(prior.func) != "getattr":
        return False
    if dotted(prior.func) == "getattr" and len(prior.args) >= 2:
        key = prior.args[1]
        if isinstance(key, ast.Constant) and key.value != fn.short:
            return False
    return _safe_form(fn, lens)


def _operator(site, fn, lens):
    inner = site.node.func
    if not isinstance(inner, ast.Call) or not fn.owner:
        return False
    constructor = dotted(inner.func)
    import_name = constructor.partition(".")[0]
    mod = lens.imports[site.host.module].get(import_name)
    if not mod or mod + constructor[len(import_name) :] != "operator.methodcaller":
        return False
    if not inner.args or not isinstance(inner.args[0], ast.Constant):
        return False
    if inner.args[0].value != fn.short or not _safe_form(fn, lens):
        return False
    return len(site.node.args) == 1 and not site.node.keywords


def _shape(fn, args, kw):
    if any(isinstance(a, ast.Starred) for a in args) or any(k.arg is None for k in kw):
        return False
    static = any(dotted(d) == "staticmethod" for d in fn.node.decorator_list)
    extra = int(bool(fn.owner) and not static)
    return shape_matches(fn.node.args, len(args) + extra, tuple(k.arg for k in kw))


def check(site, name, lens, cues, closed=False, ports=()):
    if closed:
        return Verdict(False, "closed shield")
    if lens.calls.get(site.site) is not site:
        return Verdict(False, "foreign source anchor")
    if site.kind == "method":
        return admit(site, name, lens, ports=ports)
    if not isinstance(name, str) or name not in lens.defs or name in lens.ambiguous:
        return Verdict(False, "unknown target")
    fn = lens.defs[name]
    if fn.owner in lens.ambiguous:
        return Verdict(False, "ambiguous owner")
    return _extra(site, fn, lens, cues, ports)


def _extra(site, fn, lens, cues, ports):
    if site.kind == "operator" and _operator(site, fn, lens):
        target = site.node.func
        args = target.args[1:]
    elif site.kind == "named" and _indirect(site, fn, lens, cues):
        target = site.node
        args = target.args
    else:
        return Verdict(False, "no grounded reflection")
    if not _shape(fn, args, target.keywords):
        return Verdict(False, "arity or keyword")
    return Verdict(
        True,
        "reflective compatibility only",
        fn.name,
        "V_H",
        tuple(sorted(set(ports) | {"unresolved dispatch"})),
    )
