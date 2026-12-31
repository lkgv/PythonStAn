"""Dev planning from masked source and a token-free base graph. No observer or evaluation files."""

from __future__ import annotations

import ast
import json
import sys
from collections import Counter
from hashlib import sha256

from scripts.v31.inheritance_votes import choose, votes_for
from scripts.v31.input_audit import require_tree
from scripts.v31.native import DEV, ROOT, write

from pythonstan.frontend.semantic_index_v31 import Lens, production
from pythonstan.tcb_core.options import SemanticRole
from pythonstan.untrusted_llm.fixpoint_prompts import (
    Book,
    body,
    clip,
    compact,
    decode,
    digest,
    menu,
    outline,
    take,
)
from pythonstan.untrusted_llm.investigate_v31 import Investigator, Ticket
from pythonstan.untrusted_llm.schedule_v3 import tickets

MASK = ROOT / "runs/v31/masked"
WORK = ROOT / "runs/fixpoint"
PRIVATE = ROOT / "runs/v31/private"
BASE = WORK / "native-b/B"
LOCK = ROOT / "artifacts/v31/public/fixpoint_directory.json"
OPEN_TASK = (
    'OpenSeed. Return {"target":["id or qualified symbol"]} for one to three implementations, '
    'or {"target":"NO_VALID_TARGET"}. If the menu is insufficient you may respond instead with '
    '{"lookup":["find_subclasses","mod.Class","method",0]}, '
    '{"lookup":["lookup_mro_prefix","mod.Class","prefix",0]} or '
    '{"lookup":["find_attr_writers","attribute",0]}. Optional integer is a zero-based offset. '
    "The top 20 are a display limit. You may name any compatible repository symbol."
)
ROLE_TASK = (
    "Scheduling. One string value per input ID. Allowed values "
    + ", ".join(x.value for x in SemanticRole)
    + ', KEEP. Example shape {"0":"KEEP","1":"DISPATCH_ROUTER"}.'
)


def base_graph(uid, path):
    """Read only source-derived outputs. Require a complete no-external-input treatment."""
    row = json.loads((path / f"{uid}.json").read_text())
    if (row["uid"], row["arm"], row["settled"], row["exhausted"], row["accepted"]) != (
        uid,
        "B",
        True,
        False,
        [],
    ):
        raise ValueError("Expected settled token-free graph")
    return row["edges"]


def fixture_pool(lens, prod, site, investigator):
    """Fixture names are discoverable. Never let their popularity rerank a production offer."""
    if site is None:
        return ()
    return tuple(
        sorted(
            q
            for q in investigator.candidates(site)
            if q not in prod.defs and not production(lens.defs[q].module)
        )
    )


def offers(lens, prod, edges):
    original = Investigator(prod, edges)
    all_files = Investigator(lens, edges)
    old = {t.key: t for t in original.collect()}
    for key, site in sorted(lens.calls.items()):
        if not production(site.host.module) or site.host.name in lens.ambiguous:
            continue
        if key not in prod.calls:
            raise ValueError("Source views diverged")
        if all_files.exported.get(site.location) and any(
            q.rsplit(".", 1)[-1] == site.requested for q in all_files.exported[site.location]
        ):
            continue
        extra = fixture_pool(lens, prod, site, all_files)
        if key in old:
            t = old.pop(key)
            yield Ticket(site, t.choices, t.extras + extra, t.weights)
        elif extra:
            yield Ticket(site, extra[:20], extra[20:], (0,) * min(len(extra), 20))
    assert not old


def restore(lens, saved):
    keys = {sha256(c.site.encode()).hexdigest()[:14]: c for c in lens.calls.values()}
    if len(keys) != len(lens.calls) or saved["full"] != lens.digest:
        raise ValueError("Different masked snapshot")
    for r in saved["rows"]:
        site = keys[r["key"]]
        if not production(site.host.module):
            raise ValueError("Request outside production")
        yield Ticket(site, tuple(r["choices"]), tuple(r["extras"]), tuple(r["weights"]))


class Directory:
    def __init__(self, root, edges, locked=None):
        self.prod = Lens(root)
        self.index = Lens(root, non_test=False)
        self.inv = Investigator(self.index, edges)
        self.open = {}
        self.policy = {t.scope: t for t in tickets(root)}
        rows = (
            offers(self.index, self.prod, edges) if locked is None else restore(self.index, locked)
        )
        for t in rows:
            if t.ident in self.open:
                raise ValueError("Coordinate collision")
            self.open[t.ident] = t
        order = [q for q in self.policy if q in self.prod.defs]
        self.book = Book.build(outline(self.prod, order))
        # Only tied production candidates are resolved by production inheritance counts.
        votes = votes_for(
            self.prod,
            [{"names": [q for q in t.choices if q in self.prod.defs]} for t in self.open.values()],
        )
        self.static = {
            k: choose(list(t.choices), list(t.weights), votes) for k, t in self.open.items()
        }

    def snapshot(self):
        return dict(
            full=self.index.digest,
            production=self.prod.digest,
            prefix=digest(self.book.prefix),
            rows=[
                dict(
                    key=k,
                    choices=t.choices,
                    extras=t.extras,
                    weights=t.weights,
                    static=self.static[k],
                )
                for k, t in self.open.items()
            ],
        )

    def batches(self, n=8, limit=64):
        items = [
            q
            for q, item in self.policy.items()
            if q in self.prod.defs and item.unary is None and item.score > 0
        ][:limit]
        for start in range(0, len(items), n):
            table = {str(i): q for i, q in enumerate(items[start : start + n])}
            yield table, self.role_job(table)

    def role_job(self, table):
        data = {k: [q, body(self.prod.defs[q], 510)] for k, q in table.items()}
        return self.book.job("roles", dict(task=ROLE_TASK, scopes=data), tokens=250)

    def excerpt(self, t, *, final=False):
        site = t.site
        hint = self.prod.find_attr_writers(site.receiver.rsplit(".", 1)[-1])
        return dict(
            scope=site.host.name,
            line=site.node.lineno,
            column=site.node.col_offset,
            expression=clip(ast.unparse(site.node), 290),
            host=body(site.host, 800 if final else 1150),
            assignments=take(hint, 340),
            imports=take(sorted(self.prod.imports[site.host.module].items()), 295),
            menu=menu(self.index, t),
            more=len(t.extras),
            external_symbols=[q for q in t.extras if q not in self.prod.defs][:4],
        )

    def seed_job(self, ticket):
        data = self.excerpt(ticket)
        # Real cut examples with many long signatures still keep all 20 choices.
        if len(compact(data)) > 5700:
            data["menu"] = [[r[0], clip(r[1], 110), *r[2:]] for r in data["menu"]]
        return self.book.job("seeds", dict(task=OPEN_TASK, **data), tokens=256)

    def page(self, query):
        # A writer can reveal an expression. Restrict to production sources at the boundary.
        info = self.inv.lookup(query)
        if type(query) is list and query and query[0] == "find_attr_writers":
            return [r for r in info if r[0] in self.prod.defs]
        return list(info)

    def follow_up(self, ticket, query):
        if not valid_lookup(query):
            raise ValueError("Malformed page request")
        data = self.excerpt(ticket, final=True)
        # Keep the original options visible while reserving room for actual results.
        data["menu"] = [[r[0], clip(r[1], 92), *r[2:]] for r in data["menu"]]
        available = 6250 - len(compact(data)) - len(compact(query))
        data["requested"] = query
        data["matches"] = take(self.page(query), max(0, available))
        data["task"] = (
            'OpenSeed after one lookup. Return {"target":["id or qualified symbol"]} for '
            'one to three implementations, or {"target":"NO_VALID_TARGET"}. No more lookups.'
        )
        return self.book.job("lookup", data, tokens=256)

    def decision(self, ticket, envelope):
        data = decode(envelope, ["target"])
        if data is None:
            return (), "schema or transport"
        return self.inv.choose_set(ticket, data["target"])


def valid_lookup(query):
    if type(query) is not list or len(query) not in (2, 3, 4):
        return False
    stop = len(query) - int(type(query[-1]) is int)
    if not all(type(x) is str and 0 < len(x) <= 160 and x.isprintable() for x in query[:stop]):
        return False
    if type(query[-1]) is int and not 0 <= query[-1] < 100_000:
        return False
    return (
        (query[0] == "find_attr_writers" and stop == 2)
        or (query[0] == "find_subclasses" and stop in (2, 3))
        or (query[0] == "lookup_mro_prefix" and stop == 3)
    )


def collect(uid, source=MASK, base=BASE):
    if uid not in DEV:
        raise ValueError(uid)
    root = source / str(uid)
    require_tree(uid, root)
    return Directory(root, base_graph(uid, base))


def summary(uid, d):
    jobs = [d.seed_job(t) for t in d.open.values()] + [j for _, j in d.batches()]
    counted = Counter()
    for k, t in d.open.items():
        counted["fixture_only" if t.choices[0] not in d.prod.defs else "production"] += 1
        counted["extra_fixture"] += int(any(q not in d.prod.defs for q in t.extras))
        counted["extra_prod"] += int(any(q in d.prod.defs for q in t.extras))
        counted["multi"] += int(len(t.choices) > 1)
        counted["changed"] += int(d.static[k]["rank"] != 1)
    assert len({j["label"] for j in jobs}) == len(jobs)
    sizes = sorted(sum(len(m["content"]) for m in j["messages"]) for j in jobs)
    print(
        uid,
        "review",
        len(d.open),
        dict(counted),
        "chars",
        min(sizes),
        sizes[len(sizes) // 2],
        max(sizes),
        "prefix",
        len(d.book.prefix),
        flush=True,
    )


def read(uid, source=MASK):
    root = source / str(uid)
    require_tree(uid, root)
    saved = json.loads(LOCK.read_text())[str(uid)]
    d = Directory(root, (), saved["directory"])
    if compact(d.snapshot()) != compact(saved["directory"]):
        raise ValueError("Different source or ranking")
    return d


def freeze():
    sealed = {}
    for uid in DEV:
        d = collect(uid)
        summary(uid, d)
        sealed[uid] = dict(
            directory=d.snapshot(), base_graph=digest(compact(base_graph(uid, BASE)))
        )
    if LOCK.exists() and compact(json.loads(LOCK.read_text())) != compact(sealed):
        raise ValueError("Refusing to replace an existing plan")
    write(LOCK, sealed)


if __name__ == "__main__":
    if sys.argv[1:] == ["record"]:
        freeze()
    elif sys.argv[1:] == ["check"]:
        for uid in DEV:
            summary(uid, read(uid))
    else:
        raise SystemExit("Use record or check.")
