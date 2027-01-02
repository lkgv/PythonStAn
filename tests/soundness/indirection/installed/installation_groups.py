"""Record exposure through aliases, qualified imports and re-exports.

A local descriptor is linked through the actual allocation operand. Independent
classes named like it, or imports elsewhere in the host, are never counted.
"""

from __future__ import annotations

from collections import Counter, defaultdict

from pythonstan.tcb_core.gates.indirection_v31.installation_index import Failure, ir, unique
from pythonstan.tcb_core.gates.indirection_v31.installation_routes import channel


def exposure(scanner, row):
    links = []

    def add(kind, stage):
        links.append((kind, stage.site, stage.symbol))

    for step in row.path:
        if step.operation in ("field-alias", "raw-entry"):
            add("namespace-alias", step)
        elif step.operation == "class-replacement":
            add("conditional-rebinding", step)
        elif step.operation == "latest-write":
            add("post-install", step)
        elif step.operation == "external-bootstrap":
            add("framework", step)
        elif step.operation == "install-decorator" and step.symbol == "functools.cached_property":
            add("standard-lazy", step)
    descriptor = unique(
        [step for step in row.path if step.operation == "descriptor" and step.site == row.statement]
    )
    if not descriptor:
        return sorted(set(links))
    add("signed-descriptor", descriptor)
    ctor = unique(
        [
            step
            for step in row.path
            if step.operation == "allocate" and step.symbol == descriptor.symbol
        ]
    )
    if not ctor:
        return sorted(set(links))
    u, call = scanner.w.layout[ctor.site]
    if not isinstance(call, ir.IRCallStmt):
        return sorted(set(links))
    try:
        origin = scanner.symbol(u, call.func_var, ctor.site)
    except Failure:
        origin = None
    if not origin or origin.kind != "class" or origin.name != descriptor.symbol:
        return sorted(set(links))
    imports = []
    for op in origin.path:
        if op.operation not in ("import", "alias", "qualified"):
            continue
        host, stmt = scanner.w.layout[op.site]
        # All links must already occur on the terminal proof.
        if op not in row.path:
            continue
        if op.operation == "import" and isinstance(stmt, ir.IRImportStmt):
            imports.append((op, host, stmt))
            add("signed-import", op)
            key = stmt.imported_symbol or stmt.module_qualname.partition(".")[0]
            if key and key != stmt.target_var:
                add("signed-alias", op)
        if op.operation == "qualified":
            add("signed-qualified", op)
        if (
            op.operation == "alias"
            and isinstance(stmt, ir.IRCopyVar)
            and stmt.target.isidentifier()
        ):
            add("signed-alias", op)
    if len({h.module_qualname for _, h, _ in imports}) > 1:
        for op, host, _ in imports:
            if host.module_qualname != u.module_qualname:
                add("signed-reexport", op)
    return sorted(set(links))


def group(rows, notes, *, diagnostic=False):
    groups = defaultdict(list)
    for i, row in enumerate(rows):
        groups[row.caller, row.span, row.target, row.statement].append(i)
    result = []
    for (host, span, target, site), indices in sorted(groups.items()):
        candidates = [rows[i] for i in indices]
        winner = min(candidates, key=lambda x: (len(x.gaps), len(x.path), x.family))
        method = "pending" if diagnostic else channel(winner)
        if not diagnostic and any(channel(r) != method for r in candidates):
            raise ValueError("mixed route")
        tags = {name for i in indices for name, _, _ in notes[i]}
        result.append(
            dict(
                caller=host,
                target=target,
                span=span,
                statement=site,
                family=winner.family,
                routes=indices,
                channel=method,
                framework="framework" in tags,
                tags=sorted(tags),
            )
        )
    return result


def duplicate_counts(positions):
    links = Counter((p["caller"], p["target"]) for p in positions)
    return dict(
        positions=len(positions),
        identities=len(links),
        repeated_identities=sum(n > 1 for n in links.values()),
        excess_positions=len(positions) - len(links),
        max_positions=max(links.values(), default=0),
        multiple_receipts=sum(len(p["routes"]) > 1 for p in positions),
    )


def metadata(scanner, rows):
    return [exposure(scanner, r) for r in rows]
