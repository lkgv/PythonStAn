"""Publish matched type and negative diagnostics without changing registered scores."""
from __future__ import annotations

from collections import Counter
import json
from statistics import median
import sys
from types import MappingProxyType

from scripts.s3 import native_controls
from scripts.s3.report_inference import NAMES, number, table
from scripts.s3.report_primary import index, load, subset
from scripts.v31.native_report import PUB

FILE = PUB / "SCALE3_SAFETY.md"
KEYS = ("uid", "module", "scope", "name")
STATES = MappingProxyType({"same_closed": "Already closed", "open_to_closed": "Open to closed",
          "empty_to_closed": "Empty to closed", "changed_closed": "Changed closed set",
          "incomplete": "Incomplete", "different_types": "Different run", "ambiguous_or_missing": "Unresolved"})


def code(x):
    return "`" + x.replace("|", "&#124;") + "`"


def types(s):
    return ", ".join(map(code, json.loads(s))) or "–"


def evidence(items, mode, prod):
    values = index(items, *KEYS, arm="L", mode=mode, production=prod)
    static = index(items, *KEYS, arm="P0", mode=mode, production=prod)
    base = index(items, *KEYS, arm="B", mode=mode, production=prod)
    assert static.keys() == values.keys()
    rows = []
    for k, item in values.items():
        assert (item["predicted"], item["missing"]) == (static[k]["predicted"], static[k]["missing"])
        _, mod, qual, name = k
        writers = ", ".join(str(i[0]) for i in json.loads(item["statements"] or "[]"))
        rows.append([code(mod+"."+qual), code(name), types(item["predicted"]), types(item["missing"]),
                     "yes" if k in base else "no", STATES[item["origin"]], writers or "–"])
    header = ("Lexical scope", "Slot", "Closed prediction", "Missed observation", "B flag", "L origin", "IR lines")
    return table(header, rows)


def locations(items):
    head = ("Build", "Files", "Arm", "Flags", "Already closed", "Changed closed set", "Open to closed",
            "Empty to closed", "Other")
    rows = []
    for mode, subset_name, prod in (("full", "Production", 1), ("full", "Test only", 0), ("library", "Production", 1)):
        for arm in ("B", "P0", "L"):
            counts = Counter(r["origin"] for r in subset(items, mode=mode, production=prod, arm=arm))
            a = [counts[x] for x in ("same_closed", "changed_closed", "open_to_closed", "empty_to_closed")]
            rows.append((mode, subset_name, arm, counts.total(), *a, counts.total()-sum(a)))
    return table(head, rows)


def runs():
    records = load("reproducibility")
    initial = index(load("runtime"), "uid", "mode", "arm", k=200)
    rows, timing = [], []
    for r in records:
        old = initial[r["uid"], r["mode"], r["arm"]]
        assert old["receipt"] == r["original"]
        fields = ("raw", "edges", "types", "attempts", "admissions", "roles_plan", "selection_plan", "queries_plan")
        diff = [field for field in fields if not int(r[field])]
        timing.append(abs(float(r["solver_cpu"])/float(old["solver_cpu"]) - 1))
        rows.append([NAMES[r["uid"]], r["mode"], r["arm"], ", ".join(diff) or "–", r["scopes"],
                     number(old, "solver_cpu"), number(r, "solver_cpu"), number(r, "read_cpu")])
    header = ("Project", "Build", "Arm", "Different signatures", "Scopes read", "First CPU", "Repeat CPU", "Read CPU")
    matches = sum(r["equal"] == "True" for r in records)
    assert len(records) == 18
    total = sum(float(r["treatment_cpu"]) + float(r["read_cpu"]) for r in records)
    return f"""## Independent repeatability check

The 18 extra diagnostics ran on the three large projects, covering both builds of B, P0 and L. Each used a fresh process with the registered source, inputs, budget and decisions. All scores in the main comparison still come from the first experiment. No provider call or additional scored treatment entered it.

**{matches} of 18** repeats matched all eight signatures for native edges, exported edges, type records, seed attempts, admissions and the three input plans. The median absolute change in solver CPU relative to the original run was {median(timing):.2%}. The range was {min(timing):.2%} to {max(timing):.2%}. This is a timing sensitivity diagnostic on those runs only.

Each extra read started after the solver and standard measurement had ended. It indexed every module and function scope without loading an observed coordinate. A separate process joined these records to the failure ledger. Read CPU measures the additional projection and indexing pass. Total repeat treatment CPU plus read CPU was {total:,.2f} seconds, excluding final serialization and the later evidence join.

""" + table(header, rows)


def retention():
    rows = []
    data = load("library_retention")
    for a in ("P0", "C0", "L", "CL"):
        for policy in ("convention", "inclusive"):
            batch = list(subset(data, k=200, arm=a, roots=policy))
            assert len(batch) == 9
            fields = ("retained", "nested", "private", "checked", "false_silence_count")
            rows.append((a, policy, *(sum(int(v[k]) for v in batch) for k in fields)))
    return table(("Arm", "Surface", "Retained", "Nested", "Private", "Checked", "False silences"), rows)


INTRO = """# Pyxis 3.1 · Safety and repeatability

[Primary results](SCALE3_PRIMARY_REPORT.md) · [Paired anchors](SCALE3_PAIRED_ANCHORS.md) · [Failure coordinates](scale3_protected_incidents.csv)

A closed type prediction fails if it excludes a concrete runtime observation under the locked identity and ancestry rules. All flags remain in the primary scores. Runtime substitution, a mock or a test-only definition can explain why a mismatch appears. None is an exemption. A false silence is a separate reachability error.

## Where the type exclusion appears

The tables use Scale-3. The other six projects have no residual type flags on P0 or L. The full build partitions its flags into production and test files. The library solve has independent predictions on production source. It uses the registered ancestry check. No row should be added across builds.

Stored refers to the inputs that the registered client reads before statement refinement. It combines scoped variable and return slots with captured cells for free variables. In the defining scope it omits the cell bound there. Empty therefore means the client read no value at this stage. The solver may still hold a value in a separate cell.

Already closed means the input and projection have the same closed set of exact types. Changed closed set means both were closed but differed. Open includes unresolved and speculative inputs. Other includes ambiguous lexical matches, incomplete results or a repeat with different types. The first point at which an exclusion is visible need not be its cause."""


LEDGER = """## Coordinate ledger

Both protected arms fail at precisely these coordinates with the same predicted and missed types. The B column records whether the unassisted baseline has a flag at the same coordinate. Origin and writer lines describe the guided repeat. Lines refer to the masked input and can repeat when a source statement lowers to several instructions. A captured free variable may have no writer in this scope. The recorded inputs and one-step operands are in the [origin evidence](scale3_origin_evidence.json)."""


def report():
    items = load("origin_locations")
    return "\n\n".join((INTRO, locations(items), LEDGER, "### Full build · production", evidence(items, "full", 1),
                         "### Full build · test files", evidence(items, "full", 0),
                         "### Library build · production", evidence(items, "library", 1),
                         "## Negative reachability", native_controls.aggregate(),
                         "### Library surface checks across all nine projects", retention(),
                         "Neither policy can demonstrate useful dead-code detection on an empty retained set.",
                         runs(), "[All clocks and signatures](scale3_reproducibility.csv) · "
                         "[All locations](scale3_origin_locations.csv) · [Exception paths](scale3_exception_paths.csv)")) + "\n"


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build once, or no arguments for replay")
    body = report()
    if sys.argv[1:]:
        FILE.write_text(body)
    assert FILE.read_text() == body
    print(FILE.name, len(body))
