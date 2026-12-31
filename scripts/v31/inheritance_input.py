"""Extract ordering, names, weights and shields without any dynamic or model answers."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.v31.native import ART, DEV, write
from scripts.v31.native_report import PUB


def compact(uid, control):
    lock = json.loads((ART / f"stage2/tickets/{uid}.json").read_text())
    assert lock["uid"] == uid and lock["source"] == control["source"]
    rows = {r["identifier"]: r for r in lock["rows"]}
    assert len(rows) == len(lock["rows"])
    items = []
    for key, item in zip(lock["scheduled"], control["offers"], strict=True):
        row = rows[key]
        assert item["key"] == key and row["candidates"][0] == item["static"]
        items.append(
            dict(
                key=key,
                names=row["candidates"],
                weights=row["menu_weights"],
                protected=item["protected"],
            )
        )
    return dict(source=lock["source"], uid=uid, offers=items)


def prepare(output):
    source = json.loads((PUB / "method_choices.json").read_text())
    data = [compact(uid, source[str(uid)]) for uid in DEV]
    assert sum(len(v["offers"]) for v in data) == 366
    if output.exists():
        assert data == json.loads(output.read_text())
    write(output, data)


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("Pass path for private source-only inventory")
    prepare(Path(sys.argv[1]))
