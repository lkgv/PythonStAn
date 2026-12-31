"""Anonymous inputs and frozen source-only menus for isolated micro programs."""

from __future__ import annotations

import ast
import re
from dataclasses import asdict

from pythonstan.frontend.config_cues_v31 import cues
from pythonstan.frontend.semantic_index_v31 import token_id
from pythonstan.tcb_core.gates.reflect_v31 import check
from pythonstan.tcb_core.options import ContractKind
from pythonstan.untrusted_llm.dispatch_v31 import Dynamics, anonymize
from pythonstan.untrusted_llm.entry_prompt_v31 import mapping
from pythonstan.untrusted_llm.fixpoint_prompts import (
    Book, compact, decode, digest, menu, take,
)
from pythonstan.untrusted_llm.investigate_v31 import Ticket
from scripts.v31.fp_directory import Directory, OPEN_TASK, ROLE_TASK
from scripts.v31.fp_obligations import INSTRUCTIONS, SENTINEL, ScopeBook
from scripts.v31.fp_prepare import rid, validate
from scripts.v31.inheritance_votes import choose, votes_for
from scripts.v31.input_audit import files
from scripts.v31.fp_domain import digest as stable_hash

HINT = re.compile(r"(?i)(decoy|unused|trap|phantom|ground.?truth|expected_return|"
                  r"triggers?|is_closed_world|d[1-8]_\d\d|_spec\.json|target_dynamic_edges)")


def mask(names, values):
    """Preserve interface fields. Only transform evidence strings."""
    if isinstance(values, dict):
        return {k: mask(names, v) for k, v in values.items()}
    if isinstance(values, (tuple, list)):
        return [mask(names, v) for v in values]
    return anonymize(values, names) if type(values) is str else values


def add_offers(d, engine):
    for item in engine.opportunities():
        weights = {q: d.inv.score(item.site, q) for q in item.choices}
        choices = tuple(sorted(weights, key=lambda q: (-weights[q], q)))
        t = Ticket(item.site, choices, (), tuple(weights[q] for q in choices))
        d.open.setdefault(t.ident, t)
    votes = votes_for(d.prod, [{"names": list(t.choices)} for t in d.open.values()])
    d.static = {k: choose(list(t.choices), list(t.weights), votes) for k, t in d.open.items()}


class MicroDirectory(Directory):
    def _mask_symbols(self, engine):
        # Redact strips docstrings, unused module constants and leaf results.
        # Keep import and reflection spellings consistent in every evidence fragment.
        self.names = mapping(engine)
        texts = compact([engine.code, [asdict(c) for c in self.cues], list(self.index.defs)])
        words = {w for w in re.findall(r"\b[A-Za-z_]\w*\b", texts) if HINT.search(w)}
        for w in sorted(words):
            if w not in self.names or HINT.search(self.names[w]):
                self.names[w] = "aux" + digest(w)[:10]
        assert not set(self.names.values()).intersection(re.findall(r"\b\w+\b", texts))
        self.reverse = {v: k for k, v in self.names.items()}
        assert len(self.reverse) == len(self.names)


    def __init__(self, root, baseline):
        assert baseline["arm"] == "B" and not baseline["accepted"] and baseline["settled"]
        assert baseline["source_sha256"] == stable_hash(files(root))
        super().__init__(root, baseline["edges"])
        self.cues = cues(root.iterdir())
        self.engine = engine = Dynamics(
            self.index, self.cues, baseline["edges"], baseline["projection"]["anchors"]
        )
        self.ordinary = len(self.open)
        add_offers(self, engine)
        self.entry = ".".join(baseline["entry"])
        self._mask_symbols(engine)
        code = {anonymize(k, self.names): anonymize(v, self.names) for k, v in engine.code.items()}
        self.book = Book.build(dict(
            sources=code,
            settings=mask(self.names, [asdict(c) for c in self.cues]),
            entry=anonymize(self.entry, self.names),
            note="Opaque identifiers preserve equality. Ellipsis hides leaf values.",
        ))
        self.ids = {token_id(q): q for q in self.index.defs}
        self.symbols = {anonymize(q, self.names): q for q in self.index.defs}
        assert len(self.symbols) == len(self.ids) == len(self.index.defs)

    def role_job(self, table):
        return self.book.job("roles", dict(task=ROLE_TASK, scopes=mask(self.names, table)), tokens=250)

    def request(self, t):
        evidence = mask(self.names, dict(
            scope=t.scope, focus=t.focus, family=t.kind, subject=t.subject, related=t.related,
        ))
        if t.kind == "sentinel":
            return self.book.job("sentinel", dict(task=SENTINEL, **evidence), tokens=192)
        instruction = (INSTRUCTIONS[ContractKind(t.kind)]
                       + ' Use {"members":["symbol1","symbol2"]} or {"members":[]} to abstain.')
        return self.book.job("contracts", dict(task=instruction, **evidence), tokens=512)

    def opening(self, t, lookup=None):
        site = t.site
        calls = [n for n in ast.walk(site.host.node) if isinstance(n, ast.Call)
                 and ast.dump(n) == ast.dump(site.node)]
        detail = dict(scope=site.host.name, expression=ast.unparse(site.node),
                      occurrence=sorted(n.lineno for n in calls).index(site.node.lineno) + 1,
                      options=menu(self.index, t))
        if lookup is not None:
            detail["matches"] = take(self.inv.lookup(mask(self.reverse, lookup)), 2000)
            task = ('Use {"target":["id or qualified symbol"]} or {"target":"NO_VALID_TARGET"}. '
                    "No more lookups.")
        else:
            task = OPEN_TASK
        return self.book.job("seeds" if lookup is None else "lookup",
                             dict(task=task, **mask(self.names, detail)), tokens=256)

    def jobs(self):
        for i, (scopes, j) in enumerate(self.batches()):
            yield dict(role_batch=i, scopes=scopes), j
        for t in ScopeBook(self.prod).tasks():
            yield dict(task=asdict(t), key=t.key), self.request(t)
        for key, t in self.open.items():
            yield dict(site=key), self.opening(t)

    def plan(self):
        rows, jobs = [], {}
        for r, j in self.jobs():
            key = rid(j)
            assert not HINT.search(j["messages"][1]["content"])
            limit = validate(j)
            rows.append(dict(**r, request=key, budget=limit, label=j["label"]))
            assert jobs.setdefault(key, j) == j
        return dict(rows=rows, prefix=digest(self.book.prefix), input=self.index.digest,
                    directory=stable_hash(self.snapshot()), ordinary=self.ordinary,
                    reviewed=len(self.open)), jobs

    def decide(self, ticket, envelope):
        obj = decode(envelope, ["target"])
        if not obj:
            return (), "schema"
        values = obj["target"]
        if type(values) is list and all(type(x) is str for x in values):
            values = [self.ids.get(x, self.symbols.get(x, "")) for x in values]
        selected, why = self.inv.choose_set(ticket, values)
        if not selected and type(values) is list and len(values) == 1 and type(values[0]) is str:
            alt = check(ticket.site, values[0], self.index, self.cues)
            if alt.accepted:
                return (alt.target,), "reflective compatibility"
        return selected, why
