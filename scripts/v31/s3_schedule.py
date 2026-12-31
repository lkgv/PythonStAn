"""A source-pinned refinement universe and three policies over the same queries.

Extract once with the unassisted global baseline for each build. Only structural
slot identities cross the boundary. Rebind them in the new solver, never reuse
a value, proof, routing revision, private atom identifier or witness.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from time import process_time_ns
from unittest.mock import patch

from pythonstan.tcb_core import orchestrator as core
from pythonstan.tcb_core.global_base import fast_path as routing
from pythonstan.tcb_core.lattice import intern_table as ids
from scripts.v31.fp_domain import digest

STMT_LIMIT = 128
FUNCS = 2
CAPS = (16, 32, 64, 128, 200, 512)
ADMITTED = (ids.SlotKind.PRODUCER_ANCHOR, ids.SlotKind.CALL_TARGET_ANCHOR, ids.SlotKind.VAR)


def describe(s, q):
    unit = s._scopes[q.scope_id]
    desc = s._intern.get_slot(q.target_slot)
    assert desc.kind in ADMITTED and not desc.version_tag
    assert s._statement_scopes[q.stmt_id] == q.scope_id
    return [q.scope_id, q.stmt_id, unit.qualname, len(unit.stmts), q.obs_kind.value, q.target_kind.value,
            q.mode.value, desc.kind.value, desc.owner_id, desc.key_label]


def universe(s):
    # Saturate the native collector before K. It may include up to eight
    # independently sealable loads. Deduplicate by physical query identity.
    assert s.settled_publication() is not None and not s._budget_exhausted
    bound = 4 * (1 + sum(len(u.stmts) for u in s._scopes.values()) + s._intern.slot_count())
    queries = core.backfill.prioritize_sealable_queries(
        s._sym_index, s, s._intern, bound, routing.collect_session_queries)
    assert len(queries) < bound
    keys = [describe(s, q) for q in queries]
    unique = {tuple(key) for key in keys}
    assert len(unique) == len(keys)
    large = [k for k in keys if k[3] > STMT_LIMIT]
    eligible = [k for k in keys if k[3] <= STMT_LIMIT]
    return dict(source_set=digest(keys), ordered=digest(eligible), size=len(keys),
                oversize=len(large), excluded_scopes=len({k[0] for k in large}),
                scopes=len({k[0] for k in eligible}), available=len(eligible), items=eligible)


def restore(row, symbols, intern, publication):
    sid, stmt, name, size, obs, target, mode, kind, owner, label = row
    unit = symbols.get_scope_unit(sid)
    assert unit.qualname == name and len(unit.stmts) == size <= STMT_LIMIT
    assert any(s.stmt_id == stmt for s in unit.stmts)
    slot = ids.SlotDescriptor(ids.SlotKind(kind), owner, label)
    assert slot.kind in ADMITTED
    if slot.kind is ids.SlotKind.VAR:
        assert owner in symbols.scope_ids_in_project()
    else:
        assert owner == stmt and slot in (ids.make_anchor_slot_desc(stmt), ids.make_call_target_slot_desc(stmt))
    return routing.QuerySpec(stmt, sid, intern.intern_slot(slot), routing.QueryObsKind(obs),
                             routing.QueryMode(mode), routing.QueryTargetKind(target),
                             routing_revision=publication)


def role(roles, label):
    return roles.get(label, roles.get(label.removeprefix("src."), "other"))


def rank(index, rows, roles):
    # Keep the unassisted worklist's order within a priority class.
    kind = role(roles, rows[index][2])
    tier = {"router": 0, "builder": 0, "loop": 1, "hub": 1, "wrapper": 3, "sink": 4}
    return tier.get(kind, 2), index


def counts(rows, indices, roles):
    return Counter(role(roles, rows[i][2]) for i in indices)


def select(roster, cap, roles):
    assert cap in CAPS
    keys = roster["items"]
    assert roster["ordered"] == digest(keys)
    indices = sorted(range(len(keys)), key=lambda i: rank(i, keys, roles)) if roles else list(range(len(keys)))
    return indices[:cap]


class Schedule:
    def __init__(self, roster, cap, roles=None):
        self.roster, self.cap, self.roles = roster, cap, roles or {}
        self.planned, self.visits, self.interpreted = [], [], []
        self.mapping, self.time, self.costs = {}, 0, []
        self.materialized = False

    def prepare(self, symbols, view, intern, limit, _collect):
        assert not self.materialized and self.cap <= limit
        self.materialized = True
        start = process_time_ns()
        self.planned = select(self.roster, self.cap, self.roles)
        version = view.settled_publication() if hasattr(view, "settled_publication") else None
        keys = self.roster["items"]
        self.mapping = {restore(keys[i], symbols, intern, version): i for i in self.planned}
        assert len(self.mapping) == len(self.planned)
        self.time = process_time_ns() - start
        return tuple(self.mapping)

    @contextmanager
    def bind(self):
        run, evaluate = core._run_cluster, core._RefinementPass._eval_slice

        def cluster(work, task, *args, **kwargs):
            n = work.visited_queries
            value = run(work, task, *args, **kwargs)
            group = (task.representative_query, *task.dependent_consumers)
            self.visits.extend(self.mapping[q] for q in group[:work.visited_queries - n])
            return value

        def record(work, q, *args, **kwargs):
            if q not in self.mapping:
                return evaluate(work, q, *args, **kwargs)
            self.interpreted.append(self.mapping[q])
            start = process_time_ns()
            result = evaluate(work, q, *args, **kwargs)
            self.costs.append((process_time_ns() - start, result[0].is_truncated,
                               result[0].total_ir_stmts, result[1].hit_state_watchdog))
            return result

        with patch.object(core.backfill, "prioritize_sealable_queries", self.prepare), \
                patch.object(core, "_run_cluster", cluster), \
                patch.object(core._RefinementPass, "_eval_slice", record):
            yield

    def receipt(self, row):
        rs = self.roster
        keys = rs["items"]
        scheduled, seen = set(self.planned), set(self.visits)
        assert self.materialized and seen <= scheduled and len(seen) == len(self.visits)
        assert len(scheduled) == min(self.cap, len(keys)) and row["local_budget"]["visited"] == len(seen)
        assert not row["events"].get("oversize_root")
        return dict(ordered=rs["ordered"], total=rs["size"], oversize=rs["oversize"], eligible=len(keys),
                    cap=self.cap, plan=self.planned, visits=self.visits, interpreted=self.interpreted,
                    costs=self.costs, planning_ns=self.time, outside=len(keys)-len(scheduled), deadline=len(scheduled-seen),
                    planned_roles=counts(keys, scheduled, self.roles), visited_roles=counts(keys, seen, self.roles),
                    deferred_roles=counts(keys, set(range(len(keys))) - seen, self.roles))
