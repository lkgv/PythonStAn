"""Assemble the M70 report from the independently replayable tables."""
from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict

from scripts.v31.fp_micro_scores import RESULT, ARM
from scripts.v31.fp_paired_intervals import DEST
from scripts.v31.native_report import PUB

FILE = PUB / "COUPLED_MICRO_REPORT.md"


def read(name):
    with (PUB / f"coupled_micro_{name}.csv").open(newline="") as f:
        return list(csv.DictReader(f))


def table(header, rows):
    def line(row):
        cells = [str(x).replace("|", "&#124;") for x in row]
        assert len(cells) == len(header)
        return "| " + " | ".join(cells) + " |"

    return "\n".join([line(header), line([":---", *["---:"] * (len(header) - 1)]), *map(line, rows)])


def triplet(s, prefix="whole_"):
    return " / ".join(s[prefix + k] for k in ("tp", "fp", "fn"))


def case_name(uid):
    return uid[:5].upper().replace("_", "-")


TEMPLATE = """# Pyxis 3.1 M70 · DynMicro-160 coupled results

31 December 2026 · [Comparison plan](FIXPOINT_COMPARISON_PLAN.md) · [Execution](COUPLED_EXECUTION.md) · [Per-program evidence](coupled_micro.json)

**The locked model treatment reduces native false positives by five but still ties the static policy at 470 hits and 457 exact-supported hits.** It misses the 99% whole-graph F1 target on all three primary measures. Its native F1 is 94.85368%, its entry-specific F1 is 98.09810%, and its profiler-compatible F1 is 98.50449%. Both protected policies pass the observed safety checks. Both single-layer controls fail. This panel alone supplies no basis for a 57-project promotion.

## 1. Denominators and native output

All 1,440 primary sessions completed. We compared 160 isolated programs, 504 case-local reference pairs and 182 targeted pairs in each arm. A perfect program has an empty whole-graph symmetric difference. A target score uses the benchmark's target and caller rules. Precision, recall and F1 pool counts first. A native exact-supported hit is an observed pair with at least one exact derivation in the actual export. In a collapsed control, this label has lost the original provenance distinction.

{native}

B is the global base. U adds uniform local analysis. P0 is Pyxis-0 and L is Pyxis-LLM with integrated scheduling, verification and open calls. C0 and CL are their paired collapsed controls. The minus arms substitute the static policy for one component in L. The signature row is a separate decoding diagnostic described below. C0 and CL reproduce the total native FP counts of their counterparts. Safety failures are visible in type and negative judgments even where this count stays unchanged.

## 2. Which programs changed

{families}

The five gains and five losses occur across nine programs. Five false positives disappear and none appear. Perfect native graphs fall from 124 to 122. A tie in hit totals hides this churn. See the [edge ledger](coupled_micro_changes.csv) for both endpoints and all views.

{differences}

D8-09 exchanges one feasible implementation for another. A single preferred driver cannot cover both settings. D8-06 exchanges a decoy and an observed factory for omissions. This explains why higher pooled precision can coexist with fewer perfect graphs.

## 3. Entry and event views

The shared client checks a specific invocation. The basic interpreter succeeds in 39 cases. The extended interpreter succeeds in 57, and the descriptor fallback adds two. These sets overlap with the basic interpreter. All 59 checked scalar results agree and none of 65 certified inactive functions are observed. The event view adds four observed ancestor links under the profiler's asynchronous caller convention. These links receive no solver credit. The final column adds an older connected structural heuristic for historical context only.

{projection}

## 4. Uncertainty and the decoder diagnostic

{uncertainty}

Intervals use 20,000 paired resamples of 160 programs with replacement, seed 314159, with F1 recomputed from pooled counts. The two-sided exact sign test counts programs with a change in FP + FN. Estimates describe sensitivity to case mix. The suite is curated, many programs share mechanisms, and the exploratory tests have no multiplicity correction.

Fourteen model replies copied an entire displayed signature instead of a symbolic ID. The locked parser rejected them. An offline diagnostic accepts only a unique, non-truncated exact display match, then reruns the standard gate. The 14 affected sessions increased admissions from five to thirteen. New true positives are in D8-06, 07, 08, 12 and 19. The other three incremental admissions add no net observed hit. The other 146 sessions are unchanged. The diagnostic reaches 99.00794% only on the profiler-compatible measure. It stays at 457 native exact hits. Selection after inspection and the sign test of 0.0625 limit the inference. This diagnostic does not replace the primary treatment.

## 5. Safety and negative coverage

All arms score 791 sidecar type sites and 546 normal exits. Covered means the analyzer returned a corresponding record. A missing record is a coverage gap. We separately track closed claims that omit an observation, open observations absent from the positive set, and incorrectly dead exits. The reachability audit checks all 647 observed functions among 667 distinct executed endpoints summed per program. The other 20 endpoints are class or module scopes. All 166 inactive decoys are checked. One case has a module excluded by the library filter. Nine independent rechecks reproduce the original graphs, type projections and admitted supports, recovering the full function scope. No labels enter verdict construction.

{risk}

P0 and L lose seven false silences each when R10 withdraws unsupported negatives. L retains 64 of 166 inactive decoys (38.55%) and P0 retains 63 (37.95%). B still has 13 false silences. C0 and CL deliberately use the pre-withdrawal column. Applying R10 alone removes those silences in a diagnostic, so this experiment cannot attribute all protection to the value split. Each collapsed control has three independent closed-type failures even under the current guarded type projection. The older projection has four. The protected policies show none. A zero on the observed subset provides no universal guarantee.

| Case | Coordinate | Collapsed closed prediction | Observed |
| :--- | :--- | :--- | :--- |
| D2-15 | main.entry.b | NoneType | units.SubUnit |
| D5-19 | main.entry return | coro_sm.DispatchCmd | builtins.int |
| D8-18 | main.pick_region return | reg_plugins.UsCcpaDecoyPlugin | reg_plugins.EuGdprPlugin |

{failures}

## 6. Treatment and cost accounting

All 320 protected-to-collapsed pairs pass source, policy, incoming support, admission and pre-merge checks. The controls rebuild the propagation state after the matched gate. All primary sessions settled without exhaustion or deferred local queries. Timings are sums of instrumented solver measurements on a shared machine. They exclude the provider and are sensitive to concurrency.

{runtime}

Chosen targets count the explicit panel. Source atoms count accepted source choices, and admissions include further native supports. The support count can therefore exceed the number of chosen targets. Offered queries are nonlocal solver requests. Changed visits count visits in scopes with a changed policy. A stored proof can confirm an existing call. The single exported link in both protected policies is D6-01, the builder-recency proof for main.entry calling drivers.LiveDriver.send at line 7. This pair already occurs in B. Removing model A or V changes no native pair on this panel. Substituting static O reproduces P0 totals. This provides evidence of a selection effect and no incremental verified-call gain on these cases.

The [333 micro requests](micro_requests.json) used 557,487 input tokens, including 401,664 cached, and 6,582 output tokens. Estimated cost is $0.057055284, with zero truncations. Of 99 nonlocal responses, 64 offered hypotheses. Of 74 selection decisions, 57 were compatible, 14 copied displays, two failed the override rule, and one explicitly declined. No provider calls were necessary for outcome scoring, expanded coverage, the decoder comparison or resampling.

## 7. Reproduction and remaining checks

[Graph counts by family](coupled_micro_views.csv) · [Type, reach and budget counts](coupled_micro_safety.csv) · [Paired uncertainty](coupled_micro_paired.json) · [Decoder replay](micro_signature_diagnostic.json) · [Normalized decisions](micro_decisions.json)

Use CPython 3.12 with the repository dependencies, Z3, assertions enabled and PYTHONHASHSEED=0. From the repository root the first three commands check published evidence. Rebuilding raw sessions additionally requires the isolated benchmark sources. Every arm runs in its own process. Existing raw files are reused, so a fresh checkout gives the cleanest recheck.

~~~sh
python -m scripts.v31.fp_micro_tables
python -m scripts.v31.fp_paired_intervals
python -m scripts.v31.fp_micro_report

for arm in B U P0 L C0 CL -A -V -O
do
    python -m scripts.v31.fp_micro "$arm" micro
done
python -m scripts.v31.fp_all_functions
python -m scripts.v31.fp_signature_replay
python -m scripts.v31.fp_micro_scores --record
python -m scripts.v31.fp_micro_tables
~~~

Rebuilding records can change timings. Compare the counts, inputs and output digests separately. A subsequent candidate needs prospectively fixed decoding, an independent check of new exact receiver-target proofs and another full protected-versus-collapsed comparison. The Dev-6 and transfer criteria remain as specified in the plan.
"""


def native_table(view, safety):
    return table(["Arm", "Whole TP / FP / FN", "P %", "R %", "F1 %", "Perfect", "Exact hits / pairs",
                    "Target TP / FP / FN", "Target F1 %", "Decoy FP"],
                   ((a, triplet(v), *(v["whole_" + m] for m in ("precision", "recall", "f1")),
                     v["whole_perfect"], s["exact_hits"] + " / " + s["exact_exports"],
                     triplet(v, ""), v["f1"], v["decoy_fp"])
                    for a in ARM for v, s in [(view(a), safety[a])]))


def projection_table(view):
    return table(["Arm", "Entry TP / FP / FN", "F1 %", "Events TP / FP / FN", "F1 %",
                        "Events perfect", "Historical events F1 %"],
                       ((a, triplet(v), v["whole_f1"], triplet(w), w["whole_f1"], w["whole_perfect"],
                         view(a, "historical_events")["whole_f1"]) for a in ARM
                        for v, w in [(view(a, "entry"), view(a, "events"))]))


def families_table(view, views):
    return table(["Family", "Cases", "P0 TP / FP / FN", "L TP / FP / FN", "L F1 %", "L events F1 %",
                      "Signature native TP / FP / FN"],
                     ((c, v["cases"], triplet(view("P0", "native", c)), triplet(v), v["whole_f1"],
                       view("L", "events", c)["whole_f1"], triplet(view("signature", "native", c)))
                      for c in sorted({k for _, _, k in views} - {"all"}) for v in [view("L", "native", c)]))


def differences_table(changed, by_kind):
    return table(["Case", "New hit", "Lost hit", "Removed FP"],
                        ((case, *(", ".join(by_kind[case, k]) or "—" for k in ("recovered", "lost", "pruned")))
                         for case in changed))


def risk_table(safety):
    return table(["Arm", "Covered", "Closed", "Open misses", "Violations", "Dead exits",
                  "Silences before", "After", "In use", "Negatives", "Retained decoys"],
                 ((a, *(s[k] for k in ("type_audit_covered", "type_audit_closed", "type_audit_open_misses",
                                       "type_audit_violations", "type_audit_dead_exits", "before_false_silences",
                                       "after_false_silences", "current_false_silences", "current_negatives",
                                       "current_retained_decoys"))) for a in ARM for s in [safety[a]]))


def runtime_table(safety):
    return table(["Arm", "Chosen", "Source atoms", "Admitted", "Model queries offered",
                     "Changed visits", "Local visits", "Writes", "Linked calls", "CPU s", "Wall s"],
                    ((a, *(s[k] for k in ("selected", "placed", "applied", "offered", "changed_visits",
                                          "visits", "writes", "uses")),
                      round(float(s["cpu_ns"]) * 1e-9, 2), round(float(s["wall_s"]), 2))
                     for a in ARM for s in [safety[a]]))


def uncertainty_table(intervals):
    return table(["Pair", "View", "Δ F1 pp", "95% interval", "Fewer / tied / more errors", "Sign p"],
                        ((x["reference"] + " → " + x["treatment"], x["view"], x["points"],
                          f'[{x["lo"]}, {x["hi"]}]', f'{x["fewer"]} / {x["equal"]} / {x["more"]}',
                          x["p_value"]) for x in intervals))


def failures_table(cases):
    return table(["Case", "Arms", "Executed function certified unreachable"],
                     ((case_name(row["uid"]),
                       ", ".join(a for a in ("C0", "CL") if q in row["arms"][a]["reach"]["before"]["failures"]),
                       q) for row in cases for q in sorted({q for a in ("C0", "CL")
                                                           for q in row["arms"][a]["reach"]["before"]["failures"]})))


def report():
    cases = json.loads(RESULT.read_text())
    views = {(x["arm"], x["view"], x["cohort"]): x for x in read("views")}
    intervals = json.loads(DEST.read_text())
    safety = {x["arm"]: x for x in read("safety")}
    changes = read("changes")
    by_kind = defaultdict(list)
    for c in changes:
        if c["view"] == "native" and c["reference"] == "P0" and c["treatment"] == "L":
            by_kind[case_name(c["case"]), c["change"]].append(c["callee"])
    changed = sorted({case for case, _ in by_kind})

    def view(a, k="native", cohort="all"):
        return views[a, k, cohort]

    native = native_table(view, safety)
    projection = projection_table(view)
    families = families_table(view, views)
    differences = differences_table(changed, by_kind)
    risk = risk_table(safety)
    runtime = runtime_table(safety)
    uncertainty = uncertainty_table(intervals)
    failures = failures_table(cases)
    return TEMPLATE.format(native=native, families=families, differences=differences, projection=projection,
                           risk=risk, failures=failures, uncertainty=uncertainty, runtime=runtime)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    text = report()
    if sys.argv[1:] == ["--record"]:
        FILE.write_text(text)
    assert FILE.read_text() == text
