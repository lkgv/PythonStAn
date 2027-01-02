"""Read-only verification of receipt coordinates and native terminal bindings."""

from __future__ import annotations

import json
import re
from collections import Counter

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import witness_routes_v31 as native
from pythonstan.tcb_core.gates.indirection_v31.deferred_binding import need
from pythonstan.tcb_core.gates.indirection_v31.installation_routes import (
    ACCESS,
    access_reason,
    channel,
)
from pythonstan.tcb_core.gates.proof_index_v31 import _span

A = ir.IRLoadAttr
W = ir.IRStoreAttr
C = ir.IRCallStmt
F = ir.IRFuncDef
K = ir.IRClassDef
P = ir.IRCopyVar
SHAPES = {
    ir.IRAssignConst: "literal",
    ir.IRImportStmt: "import external-import guard-root wildcard-export",
    ir.IRJumpCond: "factory-branch conditional-class positive-branch",
    A: "entry-method add-to-class manager-member method-reference factory-member super-member registration-lookup external-member qualified capture-load unresolved-read lazy-shape",
    W: "attribute-name capture",
    P: "alias copy field-alias",
    K: "receiver-c3 base class-replacement metaclass owner external-bootstrap automatic-set-name",
    F: "metaclass-shape decorator-definition getter-definition host-receiver method registration-shape set-name-shape",
    ir.IRReturnStmt: "factory-return getter-return class-identity decorator-return",
    ir.IRLoadSubscr: "raw-entry pack-member",
    ir.IRAllocObj: "pos-pack",
    C: "metaclass-forward guard-operand guard-class formal-activation allocate framework-forward registration-key install-decorator method-decorator host-decorator make-property wrap-method installed-call positional-spread keyword-spread keyword argument-completion possible-bind mapping-copy mapping-constructor sequence-copy super",
    (
        A,
        W,
    ): "access-receiver access-name access-role descriptor implicit-read backing-function implicit-write",
    (C, A): "class-namespace runtime-class",
    (C, W): "class-update register latest-write source-argument",
    (C, P): "class-field declared-key",
    (C, P, W): "installation",
    (C, A, W, K): "bind",
    (F, K): "declaration",
    (C, F, K): "actual",
    (C, ir.IRAllocObj): "operand mapping-pack",
    (C, ir.IRStoreSubscr): "mapping-update",
}
KINDS = {key: cls for cls, keys in SHAPES.items() for key in keys.split()}
GENERATED = re.compile(r"\$(?:tmp|ir|block|decorator)_\d+")
DECLARED = {
    "receiver-c3",
    "owner",
    "metaclass-shape",
    "declaration",
    "class-replacement",
    "decorator-definition",
    "registration-shape",
    "set-name-shape",
    "method",
    "getter-definition",
}
ATTRS = {
    "access-name",
    "attribute-name",
    "capture",
    "capture-load",
    "unresolved-read",
    "super-member",
    "registration-lookup",
    "add-to-class",
}


def check_path(w, path):
    for action, site, symbol in path:
        need(type(site) is int and site in w.layout and type(symbol) is str, "missing_operand")
        need(not GENERATED.search(symbol), "unstable_label_" + action)
        u, op = w.layout[site]
        need(u.module_qualname not in w.tainted, "tainted")
        kind = KINDS.get(action)
        need(kind and isinstance(op, kind), "wrong_kind_" + action + "_" + type(op).__name__)
        if action in DECLARED:
            need(w.units[op.child_scope_id].qualname == symbol, "wrong_declaration_" + action)
        if action in ATTRS:
            need(op.attr_name == symbol, "wrong_member_" + action)
        if action in ("implicit-read", "implicit-write", "installed-call"):
            need(("bind", site, symbol) in path, "terminal_bind")
        if action == "host-receiver":
            need(u.qualname == symbol, "lexical_owner")
        if action == "bind" and symbol != "builtins.object.__init__":
            need(
                len(w.keys.get(symbol, ())) == 1
                and w.keys[symbol][0].kind is ir.ScopeKind.FUNCTION,
                "unsigned_function",
            )
        if action == "possible-bind":
            need(
                ("bind", site, symbol) in path
                and any(a == "argument-completion" and sid == site for a, sid, _ in path),
                "unresolved_packet",
            )
        if action == "argument-completion":
            n, keys = json.loads(symbol)
            need(
                type(n) is int
                and n >= 0
                and len(keys) == len(set(keys))
                and all(type(k) is str for k in keys),
                "bad_completion",
            )
        if action == "registration-shape":
            need(("bind", site, symbol) not in path, "fictitious_invocation")
        if action == "framework-forward":
            need(
                op.kw_args == ()
                and len(op.pos_args) == 2
                and not any(star for _, star in op.pos_args),
                "framework_packet",
            )
        if action == "installation":
            need(
                any(a == "receiver-c3" and c == symbol.rpartition(".")[0] for a, _, c in path),
                "foreign_installation",
            )


def verify(w, rows, pending):
    tally = Counter()
    for row in (*rows, *pending):
        check_path(w, row.path)
        declared = w.layout[row.statement]
        need((declared[0].qualname, _span(declared[1])) == (row.caller, row.span), "site_mismatch")
        need("member-interference" in row.gaps, "missing_gap")
        if row.level == "diagnostic":
            need(
                row in pending
                and row.family == "Pending.external-lazy.read"
                and not native.signed_target(row),
                "unsigned_admission",
            )
            need(
                "unverified-lazy-wrapper" in row.gaps and row.path[-1][0] == "unresolved-read",
                "unknown_wrapper",
            )
            continue
        need(row.level == "structural" and native.signed_target(row), "not_bound")
        reason = access_reason(w, row) if channel(row) == ACCESS else native.reason(w, row)
        need(reason is None, "not_replayable_" + str(reason))
        need(row.path[-1][1:] == (row.statement, row.target), "terminal_origin")
        need(
            ("existential-arguments" in row.gaps)
            == any(x.operation == "possible-bind" for x in row.path),
            "packet_gaps",
        )
        need(
            "unverified-lazy-wrapper" not in row.gaps and "external-lazy-binding" not in row.gaps,
            "conditional_leak",
        )
        tally.update(x.operation for x in row.path)
    return tally
