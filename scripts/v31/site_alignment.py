"""A stricter post hoc check for the three projects with source-line call traces.

The annotation-stripped AST and the re-parsed masked AST must be structurally equal.
No source coordinates, ground truth or execution data enter the ranking procedure.
"""

from __future__ import annotations

import ast
import json
import sys
from collections import Counter, defaultdict

from scripts.v31.native import NAMES, ROOT, canonical, write
from scripts.v31.native_report import PUB
from scripts.v31.profile import csv_rows

from pythonstan.clients_and_eval.masked_type_evaluator import _AnnotationStripper
from pythonstan.frontend.semantic_index_v31 import Lens

ANCHORS = (23, 41, 46)
EVIDENCE = PUB / "line_alignment.json"
STATS = PUB / "line_alignment.csv"


def span_map(uid):
    base = ROOT / f"inputs/projects/{uid}"
    return resolve_spans(base, ROOT / f"runs/v31/masked/{uid}")


def resolve_spans(base, masked_tree, *, lens=None):
    """Map verified source and masked copies without modifying an existing checkout."""
    if lens is None:
        lens = Lens(masked_tree, legacy_locations=True)
    coordinates = {}
    problems = []
    starts = Counter()
    for path in sorted(base.rglob("*.py")):
        mod = (
            ".".join(path.relative_to(base).with_suffix("").parts)
            .removesuffix(".__init__")
            .removeprefix("src.")
        )
        masked = lens.modules.get(mod)
        if masked is None:
            continue
        stripped = ast.fix_missing_locations(
            _AnnotationStripper().visit(ast.parse(path.read_bytes()))
        )
        if ast.dump(stripped) != ast.dump(masked):
            problems.append(mod)
            continue
        for old, new in zip(ast.walk(stripped), ast.walk(masked), strict=True):
            if isinstance(old, ast.Call):
                starts[mod, old.lineno] += 1
                coordinates[new] = (old.lineno, old.end_lineno, old.col_offset, old.end_col_offset)
    mapping = {}
    for c in lens.calls.values():
        mod = c.host.module
        if (loc := coordinates.get(c.node)) is not None:
            mapping[c.site] = (loc, starts[mod, loc[0]] == 1)
    return mapping, dict(modules=len(lens.modules), unmapped_modules=len(problems))


def source_map(uid):
    spans, stats = span_map(uid)
    return {key: (coords[0], unique) for key, (coords, unique) in spans.items()}, stats


def trace(uid):
    rows = json.loads((ROOT / f"_llm_tuning_workspace/traces/{uid}.json").read_text())["sites"]
    table = defaultdict(set)
    for location, values in rows.items():
        caller, line = location.rsplit(":", 1)
        table[canonical(caller), int(line)].update(canonical(q) for q in values)
    return table


def project(uid, rows):
    mapping, stats = source_map(uid)
    observed = trace(uid)
    evidence = {}
    for r in rows:
        site = f"{r['scope']}@{r['line']}.{r['column']}"
        if site not in mapping:
            evidence[r["key"]] = None
            continue
        line, unique = mapping[site]
        present = observed.get((r["scope"], line), set())
        evidence[r["key"]] = dict(
            one_call=unique,
            line_observed=bool(present),
            corroborated=sorted(set(r["verified_menu"]) & present),
        )
    return dict(stats=stats, events=evidence)


def classify(rows, proof, arm):
    out = Counter()
    for r in rows:
        event = proof["events"][r["key"]]
        choice = r[arm]
        hit = r[arm + "_hit"]
        out["tickets"] += 1
        out["selected"] += int(choice is not None)
        out["hits"] += hit
        if event is None:
            continue
        assert set(event["corroborated"]) <= set(r["verified_menu"])
        out["mapped"] += 1
        out["trace_line"] += int(event["line_observed"])
        out["unique_mapped"] += int(event["one_call"])
        out["unique_observed"] += int(event["one_call"] and event["line_observed"])
        out["unique_observed_picks"] += int(
            event["one_call"] and event["line_observed"] and choice is not None
        )
        out["mapped_hits"] += hit
        out["unique_pair_hits"] += hit * event["one_call"]
        match = int(choice in event["corroborated"])
        out["line_hits"] += match
        out["unique_hits"] += match * event["one_call"]
    assert out["line_hits"] <= out["mapped_hits"] <= out["hits"]
    assert out["unique_hits"] <= out["line_hits"] and out["unique_hits"] <= out["unique_pair_hits"]
    return out


def aggregate(all_rows, proofs):
    output = []
    for arm in ("static", "model"):
        whole = Counter()
        for uid, rows in all_rows.items():
            proof = proofs[str(uid)]
            assert {r["key"] for r in rows} == proof["events"].keys()
            totals = classify(rows, proof, arm)
            output.append(dict(arm=arm, project=NAMES[uid], **totals))
            whole.update(totals)
        output.append(dict(arm=arm, project="Anchor-3", **whole))
        print(arm, dict(whole))
    return output


def report(record):
    from scripts.v31.check_public import load

    tickets = json.loads((PUB / "selector_receipts.json").read_text())
    cohorts = {u: [r for r in tickets if r["uid"] == u and r["scheduled"]] for u in ANCHORS}
    if record:
        write(EVIDENCE, {str(u): project(u, rows) for u, rows in cohorts.items()})
    proofs = json.loads(EVIDENCE.read_text())
    scores = aggregate(cohorts, proofs)
    if record:
        csv_rows(STATS, scores)
    assert load(STATS.name) == [{k: str(v) for k, v in row.items()} for row in scores]


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["record"]):
        raise SystemExit("Use Python with assertions enabled, optional record")
    report(bool(sys.argv[1:]))
