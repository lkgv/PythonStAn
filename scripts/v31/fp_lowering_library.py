"""Independent treatment comparison on the library with overlapping decorator stages."""
from __future__ import annotations

import json
import sys

from scripts.v31.fp_dev_receipts import PUBLIC
from scripts.v31.fp_domain import digest
from scripts.v31.fp_transfer_panels import ARMS, compare, validate
from scripts.v31.native import write


def recipes():
    return dict(legacy=("corrected73", "invocation_p73_original"),
                unified=("unified80", "invocation_p80_original"))


def run(stem, variants, pairs, record):
    file = PUBLIC / (stem + ".json")
    if record:
        data = compare(41, "library", variants, pairs)
        validate(data, 41, "library", variants, pairs)
        write(file, data)
    receipt = json.loads(file.read_text())
    validate(receipt, 41, "library", variants, pairs)
    for name in variants:
        result = receipt["scores"][name]
        for a in ARMS:
            base = result["direct"]["Production"][a]
            g = base["graph"]
            support = base["support"]
            reach = result["arms"][a]["reach"]["combined"]
            assert reach[reach["current"]]["false_silences"] == 0
            print(name, a, g["hits"], g["exports"], g["exact_hits"],
                  support["joint"]["hits"], base["paths"]["5"]["supported"],
                  base["paths"]["5"]["unsupported"])
    for label, arms in receipt["moves"].items():
        for a in ARMS:
            x = [r for r in arms[a]["Production"] if r[0] == "joint"]
            print(label, a, len(x), sum(r[-1] for r in x))
    print(stem, digest(receipt))
    return receipt


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise SystemExit("Use --build to record matched transfers")
    run("lowering_library", recipes(), (("legacy", "unified"),), bool(sys.argv[1:]))
