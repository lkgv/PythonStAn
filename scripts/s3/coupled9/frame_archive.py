"""Private post-solve lineage capture. This module has no reader or admission path.

Capable of tracing a receiver across calls without accepting a name,
a guessed line or a receiver of the same class as physical evidence.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from collections import defaultdict
from tempfile import NamedTemporaryFile

from pythonstan.tcb_core.global_base.contract_store import Write

CAPTURE = frozenset(("B", "-V", "P0", "L", "Allocate"))
_SYMBOLS = frozenset(
    (
        "INSTANCE",
        "FUNCTION",
        "BOUND_METHOD",
        "CLASS",
        "MODULE",
        "PROPERTY_DESC",
        "STATICMETHOD_DESC",
        "CLASSMETHOD_DESC",
        "SUPER_PROXY",
        "CLASS_REP",
        "PARTIAL_CALLABLE",
    )
)


def _describe(atom):
    name = atom.qualname if atom.kind.name in _SYMBOLS else ""
    return atom.kind.name, name, atom.class_qualname, atom.alloc_stmt_id, atom.receiver_atom


def _row(slot, value):
    return [
        slot.kind.name,
        slot.owner_id,
        slot.key_label,
        slot.version_tag,
        list(value.v_exact),
        list(value.v_heur),
        list(value.omega_open),
    ]


def _edge(site, edge):
    return (site, edge.caller_scope, edge.callee_qualname, edge.callsite_line, edge.provenance)


def _entries(s, base):
    frames = s._frames
    identities = defaultdict(list)
    for uid, scope in s._scopes.items():
        identities[scope.qualname].append(uid)
    entries = set()
    for site, _, name, _, via in base:
        if site < 0 or via != "Exact":
            continue
        for uid in identities.get(name, ()):
            for bit in (0, 1) if uid in frames.scopes else (-1,):
                route = uid, bit, site
                if Write._current(s, route):
                    entries.add(route)
    return sorted(entries)


def extract(s):
    """Take an immutable snapshot of the already published result."""
    revision = s.settled_publication()
    assert revision is not None and not s._budget_exhausted
    table = s._intern
    base = sorted(_edge(i, e) for i, group in s._calls_by_stmt.items() for e in group)
    details = dict(
        scopes={i: u.qualname for i, u in s._scopes.items()},
        slots={i: _row(table.get_slot(i), v) for i, v in s._vals.items()},
        atoms=[_describe(table.get_atom(i)) for i in range(table.atom_count())],
        ports=[(p.kind.name, p.site_stmt_id, p.target_atom) for p in table._ports],
        frames={
            k: sorted(getattr(s._frames, k))
            for k in ("clean", "active", "external", "routes", "supported", "scopes")
        },
        entered=_entries(s, base),
        base=base,
        raw=sorted(_edge(i, e) for i, e in s.call_edges_by_statement()),
        observation=sorted(
            [u, i, bool(v.callee_closed), bool(v.opaque_effect), bool(v.binding_errors)]
            for (u, i), v in s._call_evidence.items()
        ),
    )
    assert s.settled_publication() is revision
    return details


def commit(path, content):
    """Publish a complete local file or refuse an existing file, even on a race."""
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(content)
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, path)
    return hashlib.sha256(content).hexdigest()


def encoding(obj):
    return json.dumps(obj, separators=(",", ":"), allow_nan=False).encode()


def publish(path, details, raw):
    assert raw["label"] in CAPTURE
    body = {
        **details,
        **{
            key: raw[key]
            for key in (
                "engine",
                "seal",
                "baseline",
                "source_sha256",
                "uid",
                "mode",
                "label",
                "queries_sha256",
            )
        },
    }
    content = gzip.compress(encoding(body), compresslevel=2, mtime=0)
    return commit(path, content)
