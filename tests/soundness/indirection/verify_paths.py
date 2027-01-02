"""Independent structural checks on already generated source receipts."""

from collections import Counter

from pythonstan.tcb_core.gates.proof_index_v31 import _span

SITES = {
    "IRClassDef": {"class", "subclass-registration"},
    "IRFuncDef": {"definition", "lexical-owner", "subclass-hook", "declared-default"},
    "IRImportStmt": {"import"},
    "IRCopyVar": {"copy", "bound-read", "iteration-binding"},
    "IRAssignConst": {"literal"},
    "IRAllocObj": {"table", "sequence", "source-readonly", "argument-shape"},
    "IRUnaryOp": {"iter-init", "iter-next"},
    "IRStoreAttr": {"store"},
    "IRLoadSubscr": {"lookup", "unpack"},
    "IRStoreSubscr": {"write", "register"},
    "IRReturnStmt": {"return"},
}
ATTR = {
    "member",
    "field",
    "class-field",
    "name",
    "export",
    "getter",
    "module-attribute",
    "submodule",
    "external-attribute",
}
SITES["IRLoadAttr"] = ATTR | {"actual"}
SITES["IRClassDef"].add("actual")
SITES["IRCallStmt"] = ATTR | {
    "lookup",
    "table",
    "write",
    "register",
    "actual",
    "key-default",
    "split",
    "normalize-key",
    "read-only-proxy",
    "mapping-copy",
    "decorator-registration",
    "registrar-call",
    "registration-forward",
    "caller-bind",
    "incoming",
    "construct",
    "bind",
    "open-arity",
    "class-call",
    "initialize",
    "invoke",
    "import-module",
    "symbol",
    "getattr-symbol",
    "object-init",
    "inherited-init",
    "initializer-entry",
}
MARKERS = {"lookup", "symbol", "getattr-symbol", "module-attribute"}


def verify_rows(w, records):
    """Check IDs, positions, operation and declaration links. No value inference."""
    seen = set()
    counts = Counter()
    for item in records:
        u, op = w.layout[item.statement]
        assert (
            type(op).__name__ == "IRCallStmt" and item.statement not in u.compiler_only_dispatch_ids
        )
        assert (u.qualname, _span(op)) == (item.caller, item.span)
        assert len(w.keys[item.target]) == 1 and len(w.keys[item.caller]) == 1
        assert item.target not in w.lens.ambiguous and item.caller not in w.lens.ambiguous
        assert item.level in {"conditional", "positive-only", "fixed-source"}
        assert item.level != "fixed-source" or not item.gaps
        assert item.level != "positive-only" or "mutable-mapping" in item.gaps
        assert tuple(sorted(set(item.gaps))) == item.gaps
        assert item.family.startswith("P03.") and len(item.path) > 1
        assert any(step.operation in MARKERS for step in item.path)
        assert (item.path[-1].site, item.path[-1].symbol) == (
            item.statement,
            item.target,
        )
        key = (item.caller, item.span, item.target, item.statement)
        assert key not in seen
        seen.add(key)
        for step in item.path:
            host, site = w.layout[step.site]
            assert host.module_qualname not in w.tainted
            assert step.operation in SITES.get(type(site).__name__, ()), (
                step.operation,
                type(site).__name__,
            )
            if step.operation in {
                "class",
                "definition",
                "subclass-hook",
                "subclass-registration",
            }:
                assert w.units[site.child_scope_id].qualname == step.symbol
            counts[step.operation] += 1
    return dict(counts)
