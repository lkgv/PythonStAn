"""Check source pins and import only approved blobs. The caller handles Git outside analysis."""

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def projects(*, include_anchors=False):
    rows = json.loads((ROOT / "artifacts/v31/public/pilot_sources.json").read_text())
    cohort = json.loads((ROOT / "benchmark/dypybench/pass_cohort.json").read_text())["projects"]
    ref = {p["project_id"]: p for p in cohort}
    if sorted(r["uid"] for r in rows) != [15, 17, 28]:
        raise ValueError("Wrong pilot")

    if include_anchors:
        anchors = json.loads((ROOT / "artifacts/v31/public/anchor_sources.json").read_text())
        if sorted(r["uid"] for r in anchors) != [23, 41, 46]:
            raise ValueError("Wrong anchors")
        rows.extend(anchors)
    for r in rows:
        item = ref[r["uid"]]
        if r["pin"] != item["commit"] or r["url"] != item["origin"]:
            raise ValueError("Mismatched source pin")
        yield r


def install(row, folder):
    origin = folder / str(row["uid"])
    output = ROOT / "inputs/projects" / str(row["uid"])
    for rel, digest in row["files"].items():
        source = origin / rel
        path = output / rel
        if not source.resolve().is_relative_to(origin.resolve()) or source.is_symlink():
            raise ValueError("Unexpected staged path")
        if not path.resolve().is_relative_to(output.resolve()) or path.is_symlink():
            raise ValueError("Unexpected output path")
        blob = source.read_bytes()
        if hashlib.sha256(blob).hexdigest() != digest:
            raise ValueError("Source mismatch " + rel)
        if path.exists() and path.read_bytes() != blob:
            raise ValueError("Modified source " + rel)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as f:
                f.write(blob)
    print(row["uid"], row["pin"], len(row["files"]), "verified")


def main():
    if sys.argv[1] == "pins":
        for item in projects(include_anchors="--all" in sys.argv[2:]):
            print(item["uid"], item["url"], item["pin"], item["tree"])
    elif sys.argv[1] == "install":
        for item in projects(include_anchors="--all" in sys.argv[2:]):
            install(item, Path(sys.argv[2]))
    else:
        raise ValueError("Use bash scripts/v31/get_sources.sh")


if __name__ == "__main__":
    main()
