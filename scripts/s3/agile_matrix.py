"""Validate the research design before selecting work. No solver or model access."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PUBLIC = ROOT / "artifacts/v31/public"
INPUT = PUBLIC / "scale3_agile_paths.psv"
MATRIX = PUBLIC / "scale3_agile_matrix.csv"
TRACKS = {
    "R": "Opportunity discovery",
    "P": "Physical proofs",
    "D": "Python dispatch",
    "O": "Implicit calls",
    "S": "Static competition",
    "G": "Proof search",
    "L": "Model advice",
    "W": "Cost and scheduling",
    "A": "Adversarial safety",
    "B": "Library transfer",
    "M": "Measurement",
    "I": "System integration",
}
PROJECTS = (6, 39, 40, 15, 17, 23, 28, 41, 46)
SCOPE = {
    "replay": ("shared input", "replay", "Screen only. Confirm every gain in the native solver."),
    "native": (
        "full",
        "native",
        "Confirm identical seed, role, K and observation hashes in both arms.",
    ),
    "library": (
        "library",
        "native",
        "Discovery and inputs must be independently rebuilt without clients.",
    ),
    "audit": (
        "development evidence",
        "audit",
        "Attempt to falsify the claim. Retain every counterexample.",
    ),
}
METRICS = {
    "explain": "Account for every input ID, including unknown and missing. No efficacy credit.",
    "pairs": "Net positive distinct observed pairs and no drop in witnessed share at matched work.",
    "joint": (
        "Net positive retained raw and exported Exact pairs on the same line. No baseline loss."
    ),
    "transfer": "Positive net library hits without a loss of witnessed share or a new safety flag.",
    "cost": "Match coverage with fewer attempts. Report all CPU components and repeats.",
    "identity": "Identical outputs and dependencies under both runs, including after invalidation.",
    "safety": "Zero new unsound closures, false silences, dead exits or cross-stratum authority.",
    "stability": "No reversal of the tested qualitative claim on the named sensitivity check.",
}
HEAD = [
    "id",
    "wave",
    "stage",
    "priority",
    "intervention",
    "control",
    "primary",
    "failure",
    "depends",
]


def parents(path):
    return tuple() if path["depends"] == "-" else tuple(path["depends"].split(","))


def check(paths):
    all_ids = {f"{t}{n:02}" for t in TRACKS for n in range(1, 7)}
    ids = [r["id"] for r in paths]
    if set(ids) != all_ids or len(ids) != len(all_ids):
        raise ValueError("Missing or duplicated research path")
    by_id = {r["id"]: r for r in paths}
    if len({r["intervention"] for r in paths}) != len(paths):
        raise ValueError("Duplicate intervention")
    for r in paths:
        if list(r) != HEAD or not all(r.values()):
            raise ValueError("Missing field")
        if any(v != v.strip() or v[0] in "=+@" or "\n" in v for v in r.values()):
            raise ValueError("Unsafe field")
        if r["stage"] not in SCOPE or r["primary"] not in METRICS:
            raise ValueError("Unknown stratum")
        if r["wave"] not in ("1", "2", "3", "4") or r["priority"] not in ("1", "2", "3"):
            raise ValueError("Unknown wave or priority")
        ps = parents(r)
        if len(ps) != len(set(ps)) or any(
            p not in by_id or by_id[p]["wave"] > r["wave"] for p in ps
        ):
            raise ValueError("Invalid predecessor")
    processed = set()
    while len(processed) < len(paths):
        now = ready(paths, processed)
        if not now:
            raise ValueError("Dependency cycle")
        processed.update(r["id"] for r in now)
    return paths


def source():
    with INPUT.open(encoding="utf-8", newline="") as f:
        return check(list(csv.DictReader(f, delimiter="|")))


def ready(paths, cleared):
    cleared = set(cleared)
    if not cleared <= {r["id"] for r in paths}:
        raise ValueError("Unknown cleared path")
    if any(not set(parents(r)) <= cleared for r in paths if r["id"] in cleared):
        raise ValueError("Incomplete dependency history")
    candidates = [r for r in paths if r["id"] not in cleared and set(parents(r)) <= cleared]
    return sorted(candidates, key=lambda r: (r["wave"], r["priority"], r["id"]))


def portfolio(paths):
    for r in paths:
        view, receipt, guard = SCOPE[r["stage"]]
        yield {
            **r,
            "track": TRACKS[r["id"][0]],
            "screen": METRICS[r["primary"]],
            "evidence": receipt,
            "view": view,
            "guard": guard,
        }


def cells(paths):
    """Unit of assignment is a paired project comparison, never a completed job."""
    for r in portfolio(paths):
        for uid in PROJECTS:
            yield {
                "cell": f"{r['id']}.p{uid}",
                "project": uid,
                "panel": "Scale3" if uid in PROJECTS[:3] else "Dev6",
                "status": "design",
                **r,
            }


def encode(rows):
    rows = list(rows)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode()


def verify(write=False):
    paths = source()
    expected = encode(cells(paths))
    if write:
        if MATRIX.exists() and MATRIX.read_bytes() != expected:
            raise ValueError("Version the new matrix separately")
        if not MATRIX.exists():
            MATRIX.write_bytes(expected)
    if MATRIX.read_bytes() != expected:
        raise ValueError("Altered research matrix")
    return hashlib.sha256(expected).hexdigest()


def html():
    template = Path(__file__).with_name("agile_map.html").read_text(encoding="utf-8")
    assert template.count("__DATA__") == 1
    rows = json.dumps(list(portfolio(source())), sort_keys=True)
    return template.replace("__DATA__", rows.replace("<", r"\u003c"))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--build", action="store_true")
    p.add_argument("--cleared", nargs="*", default=[])
    p.add_argument("--track", choices=list(TRACKS))
    p.add_argument("--stage", choices=list(SCOPE))
    p.add_argument("--path")
    p.add_argument("--html", action="store_true")
    a = p.parse_args()
    if a.html:
        verify()
        print(html(), end="")
        return
    paths = source()
    digest = verify(a.build)
    print(len(paths), len(list(cells(paths))), dict(Counter(r["stage"] for r in paths)), digest)
    if a.path:
        selected = [r for r in paths if r["id"] == a.path]
        if not selected:
            p.error("Unknown path")
        for k, v in next(portfolio(selected)).items():
            print(k, v)
        return
    for r in ready(paths, a.cleared):
        if (a.track and r["id"][0] != a.track) or (a.stage and r["stage"] != a.stage):
            continue
        print(r["id"], r["stage"], r["intervention"])


if __name__ == "__main__":
    main()
