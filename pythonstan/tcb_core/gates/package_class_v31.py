"""Positive package attribute on a star re-export that collides with a child module.

An import path can denote a submodule and also a class visible on its parent.
Keep the original module, unknown and mutation alternatives. An added class
needs a live class slot and a uniquely resolved star binding from that module.
"""
from __future__ import annotations

import ast

from pythonstan.frontend.module_exports import inspect_module_exports
from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import checked_sites_v31 as ck
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


def _doc(st):
    return isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and type(st.value.value) is str


def _meta_only(tree):
    """Allow a sibling namespace containing only private literal metadata."""
    for st in tree.body:
        if _doc(st):
            continue
        match st:
            case ast.Assign(targets=[ast.Name(id=key)], value=ast.Constant()):
                if key.startswith("_"):
                    continue
        return False
    return True


def _temporary(seq):
    if not isinstance(seq, ast.Tuple) or len(seq.elts) != 2:
        return ()
    if not all(isinstance(n, ast.Name) for n in seq.elts):
        return ()
    return tuple(n.id for n in seq.elts)


def _metadata_keys(node, module):
    """Recognize an identity copy of module.__dict__.items(), with no name mapping."""
    if not isinstance(node, ast.GeneratorExp) or len(node.generators) != 1:
        return False
    gen, = node.generators
    names = _temporary(gen.target)
    if len(set(names)) != 2 or _temporary(node.elt) != names or gen.ifs or gen.is_async:
        return False
    return ast.dump(gen.iter) == ast.dump(ast.parse(module + ".__dict__.items()", mode="eval").body)


def _update(st, name):
    match st:
        case ast.Expr(value=ast.Call(
            func=ast.Attribute(attr="update", value=ast.Call(
                func=ast.Name(id="globals"), args=[], keywords=[])),
            args=[ast.Call(func=ast.Name(id="dict"), args=[expr], keywords=[])], keywords=[],
        )):
            return _metadata_keys(expr, name)
    return False


def _after(ctx, pkg, source, tail):
    if not tail:
        return ctx.signed(pkg.qualname) is pkg
    if len(tail) != 2 or {"dict", "globals", "__all__"} & source.local_vars:
        return False
    match tail[0]:
        case ast.ImportFrom(module=None, level=1, names=[ast.alias(name=name, asname=None)]):
            companion = pkg.qualname + "." + name
            tree = ctx.lens.modules.get(companion)
            return (name.startswith("_") and tree is not None and _meta_only(tree)
                    and ctx.signed(companion) is not None
                    and name not in source.local_vars and _update(tail[1], name))
    return False


def _packaged(ctx, pkg, source, key):
    if not pkg.file_path.endswith("/__init__.py") or key.startswith("_"):
        return False
    tree = ck.source(ctx, pkg)
    if not tree:
        return False
    first = [n for n in tree.body if not _doc(n)]
    match first:
        case [ast.ImportFrom(module=name, level=1, names=[ast.alias(name="*")]), *tail]:
            return name == key and _after(ctx, pkg, source, tail)
    return False


def _included(ctx, idx, source, key):
    # The package star bit also covers unrelated unresolved names. Check
    # inclusion in the source namespace independently for this single name.
    tree = ck.source(ctx, source)
    table = idx.get_module_export_table(source.qualname)
    if table is None or tree is None or idx.has_open_star_import(source.scope_id):
        return False
    explicit, mentioned = inspect_module_exports(tree)
    if mentioned:
        return explicit is not None and key in explicit and table.explicit_all == explicit
    return key in table.defined_public_names and not any(
        isinstance(x, ir.IRImportStmt) and x.imported_symbol == "*" for x in source.stmts
    )


def _symbol(ctx, pkg, source, key):
    idx = ctx.s._sym_index
    if not isinstance(idx, ProjectSymbolIndex) or not _included(ctx, idx, source, key):
        return None
    if idx.resolve_qualname(source.qualname) is not None:
        return None
    choices = idx.resolve_scope_import(pkg.scope_id, key)
    if len(choices) != 1:
        return None
    ident, = choices
    value = ctx.slots.get_atom(ident)
    if value != ids.AtomDescriptor(ids.AtomKind.CLASS, source.qualname + "." + key):
        return None
    cls = ctx.signed(value.qualname)
    node = ctx.single(source, key)
    if cls is None or not isinstance(node, ir.IRClassDef) or node.child_scope_id != cls.scope_id:
        return None
    if node.decorator_vars or node.keyword_vars or node.metaclass_var:
        return None
    return ident


def _namespace(ctx, name):
    # A package may copy private metadata into globals. The original tamper
    # bit remains set. No client or verifier can use this to close the package.
    pkg = ctx.module.get(name)
    if not pkg or name in ctx.residuals or name in ctx.lens.ambiguous:
        return None
    if ctx.bindings[name] != [pkg] or name in ctx.blocked_classes:
        return None
    tamper = ctx.s._tamper_indexer
    if (tamper.has_sys_modules_write(name) or tamper.get_dyn_attr_write_sites(name)
            or tamper.has_pep562_hook(name)):
        return None
    return pkg


def _resolve(ctx, module, key):
    pkg, source = _namespace(ctx, module), ctx.signed(module + "." + key)
    if not pkg or not source or pkg.kind is not ir.ScopeKind.MODULE or source.kind is not ir.ScopeKind.MODULE:
        return None
    if not _packaged(ctx, pkg, source, key) or {key, None} & ctx.s._attribute_writes:
        return None
    ident = _symbol(ctx, pkg, source, key)
    return (source, ident) if ident is not None else None


def _unreplaced(ctx, u, base, name):
    """The module owner must come from one ordinary import in this file."""
    module = ctx.module.get(u.module_qualname)
    if module is None or (u is not module and base not in u.global_vars):
        return False
    st = ctx.single(module, base)
    return (isinstance(st, ir.IRImportStmt) and not st.relative_level
            and st.module_qualname == name and st.imported_symbol is None
            and not any(isinstance(t, ir.IRImportStmt) and t.imported_symbol == "*"
                        for t in module.stmts))


def _binding(ctx, unit, stmt, cache):
    watch = {}
    parent = ctx.sole(ctx.source(unit, stmt.base_var), watch)
    if parent is None or ctx.anchor(stmt) is None:
        return None
    obj = ctx.slots.get_atom(parent)
    if obj.kind is not ids.AtomKind.MODULE or not _unreplaced(ctx, unit, stmt.base_var, obj.qualname):
        return None
    key = (obj.qualname, stmt.attr_name)
    # Cache source decisions within this proof index only. Never cache the
    # parent or class value, the mutation watch, or the certificate.
    epoch = ctx.s._tamper_indexer.current_epoch()
    stamp = (*key, epoch)
    if stamp not in cache:
        cache[stamp] = _resolve(ctx, *key)
    if cache[stamp] is None or {None, stmt.attr_name} & ctx.s._attribute_writes:
        return None
    source, atom = cache[stamp]
    if ctx.signed(source.qualname) is not source or _namespace(ctx, key[0]) is None:
        return None
    if ctx.sole(ctx.source(source, stmt.attr_name), watch) != atom:
        return None
    if ctx.statement(unit, _span(stmt), ir.IRLoadAttr) is not stmt:
        return None
    return ck.positive(ctx, unit, "PackageClass", stmt, Value.from_exact_atom(atom), watch)


def _keys(ctx):
    for name, pkg in ctx.module.items():
        if not pkg.file_path.endswith("/__init__.py"):
            continue
        tree = ck.source(ctx, pkg)
        if tree is None:
            continue
        for stmt in tree.body:
            if isinstance(stmt, ast.ImportFrom) and stmt.level == 1 and stmt.module:
                if name + "." + stmt.module in ctx.module:
                    yield stmt.module


def _reads(ctx):
    names = frozenset(_keys(ctx))
    if not names:
        return
    for u in ctx.s._scopes.values():
        for stmt in u.stmts:
            if isinstance(stmt, ir.IRLoadAttr) and stmt.attr_name in names:
                yield u, stmt


def writes(ctx):
    if ctx.package_reads is None:
        ctx.package_reads = tuple(_reads(ctx))
    for u, stmt in ctx.package_reads:
        if u.scope_id in ctx.s._frames.scopes or ctx.signed(u.qualname) is not u:
            continue
        result = _binding(ctx, u, stmt, ctx.package_sources)
        if result is not None:
            yield result
