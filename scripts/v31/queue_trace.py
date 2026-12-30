"""Observer and controlled menu exchange on isolated development sessions only.

Intercept the scheduler at its return boundary. The only alternative policy
chooses native queries from this session by a previously logged structural key.
Neither execution order nor proof logic after selection is patched.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

from scripts.v31.matched import LIMIT, calculate, check, prepare
from scripts.v31.native import graph_rows, write
from scripts.v31.native_report import fingerprint
from scripts.v31.queue_stage import trace

from pythonstan.tcb_core import orchestrator as core


def slot_key(intern, slot):
    item = intern.get_slot(slot)
    return [item.kind.value, item.owner_id, item.key_label, list(item.version_tag)]


def describe(query, symbols, intern, lookup):
    return [*trace(query, symbols, lookup), query.mode.value, slot_key(intern, query.target_slot)]


def keys(items):
    return [fingerprint(q) for q in items]


def transfer(menu, items, requested):
    """Use only full identities. Refuse collisions, absent work or incomplete menus."""
    assert len(menu) == len(items) and len(requested) == LIMIT
    by_key = dict(zip(keys(items), menu, strict=True))
    assert len(by_key) == len(menu)
    order = keys(requested)
    assert len(set(order)) == LIMIT and set(order) <= set(by_key)
    return tuple(by_key[k] for k in order)


def edges(view):
    return frozenset(graph_rows(view.call_edges()))


class Journal:
    def __init__(self, destination, requested):
        self.destination = destination
        self.requested = requested
        self.trace = []
        self.at = {}
        self.before = None
        self.last = None
        self.menu = None
        self.cut = None

    def routing(self, original):
        def choose(symbols, view, intern, limit, collect):
            assert limit == LIMIT and self.menu is None
            revision = view.settled_publication()
            assert revision is not None
            self.at = {
                s.stmt_id: s
                for u in symbols.scope_ids_in_project()
                for s in symbols.get_scope_unit(u).stmts
            }

            def describe_all(menu):
                return [describe(q, symbols, intern, self.at) for q in menu]

            natural = original(symbols, view, intern, limit, collect)
            pool = (
                original(symbols, view, intern, 2 * limit, collect) if self.requested else natural
            )
            selected = (
                transfer(pool, describe_all(pool), self.requested) if self.requested else natural
            )
            self.menu = dict(
                natural=describe_all(natural),
                pool=describe_all(pool),
                selected=describe_all(selected),
            )
            assert view.settled_publication() is revision
            self.before = self.last = edges(view)
            write(self.destination / "schedule.json", self.menu)
            print(
                "menu",
                self.destination.name,
                len(pool),
                len(selected),
                fingerprint(self.menu["selected"])[:20],
                flush=True,
            )
            return selected

        return choose

    def slice(self, original):
        def capture(work, *args, **kwargs):
            cut, summary, upstream = original(work, *args, **kwargs)
            self.cut = dict(
                truncated=bool(cut.is_truncated),
                statements=cut.total_ir_stmts,
                upstream=upstream is not None,
            )
            return cut, summary, upstream

        return capture

    def record(self, work, query, view, start, result):
        sy = work.session.sym_index
        intern = work.session.intern
        now = edges(view)
        changes = [(r.mode.value, slot_key(intern, r.target_slot)) for r in work.records[start:]]
        summary, accepted = result
        row = dict(
            query=describe(query, sy, intern, self.at),
            accepted=bool(accepted),
            watchdog=bool(summary.hit_state_watchdog),
            slice=self.cut,
            changes=changes,
            added=sorted(now - self.last),
            removed=sorted(self.last - now),
        )
        self.trace.append(row)
        self.last = now
        if row["added"] or row["removed"] or len(self.trace) % 25 == 0:
            print(
                "visit",
                len(self.trace),
                query.stmt_id,
                len(changes),
                len(row["added"]),
                len(row["removed"]),
                flush=True,
            )

    def visit(self, original):
        def observed(work, query, view):
            start = len(work.records)
            self.cut = None
            result = original(work, query, view)
            self.record(work, query, view, start, result)
            return result

        return observed

    def run(self, uid, root, arm):
        plan = prepare(uid, root)
        refine = core._RefinementPass
        selection = self.routing(core.backfill.prioritize_sealable_queries)
        query = self.visit(refine._run_query)
        ev = self.slice(refine._eval_slice)
        with (
            patch.object(core.backfill, "prioritize_sealable_queries", selection),
            patch.object(refine, "_run_query", query),
            patch.object(refine, "_eval_slice", ev),
        ):
            raw, out = calculate(uid, root, arm, plan)
        check(raw)
        assert raw["local_budget"]["deferred"] == 0
        assert self.last == edges(out.pt_solver) == frozenset(raw["raw"])
        write(
            self.destination / "journal.json", dict(before=sorted(self.before), visits=self.trace)
        )
        write(self.destination / "output.json", raw)
        print("complete", arm, len(self.trace), len(raw["raw"]), len(raw["edges"]), flush=True)


def run(uid, root, dest, arm, selection):
    if arm not in ("H", "S2", "AO2") or not selection.isidentifier():
        raise ValueError("Unknown comparison")
    directory = dest / selection
    directory.mkdir(parents=True, exist_ok=False)
    requested = None
    if selection != arm:
        requested = json.loads((dest / "H" / "schedule.json").read_text())["natural"]
    Journal(directory, requested).run(uid, root / str(uid), arm)


if __name__ == "__main__":
    if not __debug__ or os.environ.get("PYTHONHASHSEED") != "0" or len(sys.argv) != 6:
        raise SystemExit("Use hash seed 0, project, source root, destination, arm, selection")
    run(int(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4], sys.argv[5])
