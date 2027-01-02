"""Bounded P03 source sketches with explicit registry or dynamic import witnesses."""

from __future__ import annotations

from pythonstan.tcb_core.gates.indirection_v31.p03_dynamic import marked
from pythonstan.tcb_core.gates.indirection_v31.p03_holders import Holders
from pythonstan.tcb_core.gates.indirection_v31.p03_support import (
    DEPTH,
    PATH,
    Frame,
    Proposal,
    Step,
    _span,
)

__all__ = ("Proposal", "Scanner", "Step", "scan")


def label(token):
    ops = {p.operation for p in token.path}
    if "lookup" in ops and ops.intersection({"symbol", "getattr-symbol", "module-attribute"}):
        return "P03.alias-import"
    if "register" in ops:
        return "P03.registered"
    if "lookup" in ops:
        if "construct" in ops:
            return "P03.factory"
        return "P03.table"
    if "symbol" in ops:
        return "P03.symbol"
    return "P03.getattr"


def level(gaps):
    if not gaps:
        return "fixed-source"
    if not set(gaps) - {"mutable-mapping", "observed-writes"}:
        return "positive-only"
    return "conditional"


class Scanner(Holders):
    def __init__(self, w):
        super().__init__(w)
        self.setup()
        self.index_literals()
        self.index_holders()

    def propose(self, u, op, v):
        if not marked(v):
            return
        packs = [(name, "tuple") for name, star in op.pos_args if star]
        packs.extend((name, "dict") for label, name in op.kw_args if label is None)
        for name, kind in packs:
            if self._pack(u, op, name, kind) is not None:
                v = v.hop("argument-shape", self.defined(u, name).stmt_id, kind)
        if v.kind == "fn":
            fn = self.known.get(v.name)
            if not fn:
                return
            receiver, _ = v.data
            frame = self.bind(u, op, fn, receiver)
            if frame is None:
                return
            gaps = () if isinstance(frame, Frame) else (frame,)
            call = v.hop("bind" if not gaps else "open-arity", op.stmt_id, fn.qualname, *gaps)
            yield fn.qualname, call
        elif v.kind == "class":
            plan = self.constructor(u, op, v)
            if plan is None:
                return
            kind, init, gaps = plan
            action = (
                "open-arity"
                if any(g.startswith("open-") for g in gaps)
                else "bind"
                if init
                else kind
            )
            witness = v.hop(action, op.stmt_id, init.qualname if init else v.name, *gaps)
            call = witness.hop("class-call", op.stmt_id, v.name)
            yield v.name, call
            if init:
                yield init.qualname, call.hop("initialize", op.stmt_id, init.qualname)

    def scan(self, focus=None):
        rows = {}
        for u, st in self.calls:
            if focus is not None and st.stmt_id not in focus:
                continue
            self.stats["searched"] += 1
            if not self.call(u, st) or st.stmt_id in u.compiler_only_dispatch_ids:
                continue
            if (
                st.target
                and st.pos_args == ((st.target, False),)
                and self.declarations.get((u.scope_id, st.target))
            ):
                continue
            for v in self.read(u, st.func_var, (), st.stmt_id, DEPTH):
                for q, proof in self.propose(u, st, v):
                    if len(proof.path) > PATH or q not in self.known or not proof.path:
                        continue
                    if any(step.site not in self.w.layout for step in proof.path):
                        self.stats["invalid-site"] += 1
                        continue
                    row = Proposal(
                        u.qualname,
                        q,
                        _span(st),
                        st.stmt_id,
                        label(v),
                        level(proof.gaps),
                        proof.path,
                        proof.gaps,
                    )
                    key = (row.caller, row.span, row.target, row.statement)
                    old = rows.get(key)
                    rank = lambda r: (len(r.gaps), len(r.path), r.family, r.path)
                    if old is None or rank(row) < rank(old):
                        rows[key] = row
        self.stats["proposals"] = len(rows)
        self.stats["root_tables"] = len(self._audit)
        self.stats["readonly_tables"] = sum(self._audit.values())
        self.stats["registered_tables"] = len(set(self.registered) | set(self.hooks))
        self.stats["memo"] = len(self.memo)
        for key in sorted(rows):
            yield rows[key]


def scan(world):
    yield from Scanner(world).scan()
