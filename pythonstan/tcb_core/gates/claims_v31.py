"""Restricted relational ClaimIR and structural admission. All literals come from the masked AST."""

from __future__ import annotations

import ast
from dataclasses import dataclass

from pythonstan.frontend.semantic_index_v31 import Lens, dotted, members

Fact = tuple[str, ...]
RET = "<return>"
CONTAINERS = frozenset({"dict", "list", "tuple", "set"})


@dataclass(frozen=True, order=True, slots=True)
class Claim:
    scope: str
    line: int
    subject: str
    fact: Fact

    @property
    def is_head(self):
        return self.line > 0

    @property
    def is_use(self):
        return self.fact[0] == "lookup"

    @property
    def is_return(self):
        return self.line == 0 and not self.is_use


def allowed_fact(fact):
    if type(fact) is not tuple or not 2 <= len(fact) <= 65:
        return False
    if not all(type(v) is str and 0 < len(v) <= 193 for v in fact):
        return False
    return _shape(fact)


def _shape(fact):
    family = fact[0]
    if family == "arg":
        return len(fact) == 2 and fact[1].isidentifier()
    if family == "outer":
        return len(fact) == 2 and fact[1] in CONTAINERS
    if family == "keys":
        return len(fact) > 2 and tuple(sorted(set(fact[1:]))) == fact[1:]
    if family == "lookup":
        return len(fact) == 3
    return False


def decode(scope, obj):
    if not isinstance(obj, dict):
        return None
    where, subject, f = obj.get("line"), obj.get("subject"), obj.get("fact")
    if type(where) is not int or where < 0 or type(subject) is not str:
        return None
    if type(f) is not list or not allowed_fact(tuple(f)):
        return None
    if not legal_position(where, subject, f[0]):
        return None
    return Claim(scope, where, subject, tuple(f))


def legal_position(where, subject, kind):
    if where == 0:
        return subject == RET
    return subject.isidentifier() and kind in {"arg", "outer"}


def simple_def(n):
    if not isinstance(n, ast.FunctionDef) or not n.body or not isinstance(n.body[-1], ast.Return):
        return False
    if getattr(n, "type_params", ()):
        return False
    if any(dotted(d) not in {"staticmethod", "classmethod", "property"} for d in n.decorator_list):
        return False
    body = tuple(members(n))
    if _private_spelling(n, body):
        return False
    if sum(isinstance(x, ast.Return) for x in body) != 1:
        return False
    return all(plain_item(x) for x in body)


def _private_spelling(n, body):
    return any(mangled(x) for x in args_of(n)) or any(
        isinstance(x, ast.Name) and mangled(x.id) for x in body
    )


def mangled(name: str) -> bool:
    return name.startswith("__") and not name.endswith("__")


def plain_item(n):
    banned = (
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.ClassDef,
        ast.Yield,
        ast.YieldFrom,
        ast.Await,
        ast.AsyncFor,
        ast.AsyncWith,
        ast.With,
        ast.Try,
        ast.TryStar,
        ast.Break,
        ast.Continue,
        ast.Global,
        ast.Nonlocal,
        ast.Delete,
        ast.NamedExpr,
        ast.Match,
        ast.AnnAssign,
        ast.Import,
        ast.ImportFrom,
        ast.Lambda,
    )
    if isinstance(n, banned):
        return False
    if isinstance(n, ast.Call) and dotted(n.func) in {
        "exec",
        "eval",
        "locals",
        "vars",
        "sys._getframe",
    }:
        return False
    return True


def args_of(fn):
    a = fn.args
    return {n.arg for n in (*a.posonlyargs, *a.args, *a.kwonlyargs) if n is not None}


def keys_of(expr):
    if not isinstance(expr, ast.Dict) or not 2 <= len(expr.keys) <= 64:
        return ()
    if not all(isinstance(k, ast.Constant) and type(k.value) is str for k in expr.keys):
        return ()
    names = tuple(sorted(k.value for k in expr.keys))
    if len(set(names)) != len(names):
        return ()
    return names


def outer(expr):
    if isinstance(expr, (ast.List, ast.ListComp)):
        return "list"
    if isinstance(expr, (ast.Dict, ast.DictComp)):
        return "dict"
    if isinstance(expr, ast.Tuple):
        return "tuple"
    if isinstance(expr, (ast.Set, ast.SetComp)):
        return "set"
    return None


def direct_facts(expr):
    result = set()
    kind = outer(expr)
    if kind:
        result.add(("outer", kind))
    keys = keys_of(expr)
    if keys and allowed_fact(("keys", *keys)):
        result.add(("keys", *keys))
    return frozenset(result)


def use(fn):
    """Proof is explicitly guarded by the runtime dispatch taking the named code object."""
    n = fn.node
    if len(n.body) < 2 or not isinstance(n.body[-1], ast.Return):
        return None
    returned = n.body[-1].value
    ass = n.body[-2]
    if not (isinstance(returned, ast.Subscript) and isinstance(returned.value, ast.Name)):
        return None
    if not isinstance(returned.slice, ast.Constant) or type(returned.slice.value) is not str:
        return None
    if not _direct_bind(ass, returned.value.id):
        return None
    return _guarded(fn, ass.value.func, returned.slice.value)


def _direct_bind(ass, name):
    return (
        isinstance(ass, ast.Assign)
        and isinstance(ass.value, ast.Call)
        and len(ass.targets) == 1
        and isinstance(ass.targets[0], ast.Name)
        and ass.targets[0].id == name
    )


def _guarded(fn, target, key):
    if isinstance(target, ast.Attribute) and fn.owner and isinstance(target.value, ast.Name):
        if target.value.id not in args_of(fn.node):
            return None
        name = fn.owner + "." + target.attr
    elif isinstance(target, ast.Name):
        name = fn.module + "." + target.id
    else:
        return None
    return ("lookup", name, key)


def guarded_by(fact, claims):
    _, scope, key = fact
    return any(
        c.is_return and c.scope == scope and c.fact[0] == "keys" and key in c.fact[1:]
        for c in claims
    )


def eligible(index: Lens, scope):
    fn = index.defs.get(scope)
    if not fn or scope in index.ambiguous or fn.owner in index.ambiguous:
        return None
    return fn if simple_def(fn.node) else None
