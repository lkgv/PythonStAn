# Pyxis 3.1 · Two offline repair studies

The [286 registered solves](SCALE3_PRIMARY_REPORT.md) used the QA-corrected S2R engine. Those inputs and results are immutable. These two follow-ups use development outcomes and [18 preselected cases](SCALE3_CASES.md). They are exploratory and do not change the registered score. They reuse the existing answers and the same nine projects. All other 48 projects remain blind.

## Scope and ordering

The [two-study protocol](SCALE3_FOLLOWUP_PROTOCOL.md) fixes both finite treatment lists. The local calibration file for each study records the exact sources, source edits, treatment keys, regression output hashes and the per-project hashes of requests, screening and votes. The signed worker reads these records before each solve. Publication of the local records follows the start of A. The cumulative B source and tests were prepared during A. Neither study selects treatments from A's scores. No paid inference or microbenchmark tuning is part of either repair.

| Item | Study A · projection | Study B · cumulative |
|---|---|---|
| Treatments | 66 | 286 |
| Scope | B, P0, L. Add NoV and −V on the three large projects. | All original choices including the six Scan runs and all six caps |
| Code | [Patch A](scale3_s6a.patch) | [Patch B, including A](scale3_s6b.patch) |
| Inputs | [Design A](scale3_s6a_design.json) | [Design B](scale3_s6b_design.json) |
| Output observer | [A](scale3_s6a_measurement.json) | [B](scale3_s6b_measurement.json) |
| Tests | 5640 passed, 2 skipped in 1733.85s (0:28:53) | 5703 passed, 2 skipped in 708.19s (0:11:48) |
| TCB boundary | 637 files passed | 640 files passed |

Both studies repeat the unassisted baseline for each full and library tree. One fresh solver process handles each cell. The stage, dataset, label identities, scope order, selection, query plan and K prefix remain paired. A second scoring pass checks every complete project and build. Stored coordinates make it possible to distinguish a wider type prediction from an open one and separate an exact proof record from a newly recovered joint pair.

## Changes and exclusions

**Study A** changes publication in the type client. The control-flow check follows exceptional paths through handlers and possible normal exits. The value check propagates incomplete dependencies through lexical cells and local copies, including deferred imports, uncertain class creation and partial assignments. A positive set can stay available when its closure cannot be justified. The study measures both retained coverage and the positive member sets of reopened coordinates.

The first A measurement attempt exposed an assertion in the legacy audit code on the PyJWT and WTForms library baselines. Neither baseline generated a score. The other 16 launches were interrupted. The [measurement adapter](../../../scripts/s3/study_measure.py) recognizes a new source of openness and retains the exact record-by-record comparison with the ordinary client. It was locked before the restarted batch. All 18 initial attempts stay in process accounting.

**Study B** adds localized proof obligations for two-hop receiver calls. A candidate must survive checks on the receiver, constructor argument binding, field initialization, owner hierarchy and method lookup. A same-name store can be disregarded only when its owner is independently disjoint. Unresolved mutation and aliases, incompatible calling conventions and unsupported external frames still veto the proof. Limited constructor-argument forwarding requires an identified allocation and matching formal. Accepted frame evidence is versioned and rechecked on changes to callers and peer support. No new global search is added to Stage 1. Scan remains the separately metered enumeration control.

**Measurement sites.** After each pass the observer records the host scopes of directed property nominations, the matching statement identities and the current frame state. Those snapshots are descriptive. They cannot identify the precise cause of an earlier refusal. Measurement reads have their own CPU counters and also fall inside the overall solve clock. The K = 512 worklist observer preserves the original native admission limit.

## QA history

Both complete suites use the unmodified test timeouts, including the 37 ms timed Z3 tests. Two timed variants failed on the first B run under CPU contention. The eight variants passed unchanged on a separately assigned CPU. The complete B suite also passed there with the same source digest. These results are consistent with scheduling sensitivity. The two skips in both final suites concern optional independently staged inputs. [All seven logs](scale3_study_qa.json) include the failed run, the two clean full runs, both boundary scans, the eight targeted tests and the 259-test verifier check.

## Reproduce the locks

Run from a checkout of this release under CPython 3.12 with Git installed. The [validation command](../../../scripts/s3/study_qa.py) checks the S2R manifest, regenerates each overlay from its edit list, verifies the observer and QA hashes, then applies both patches independently in temporary directories. It reads no private inputs and makes no model calls.

~~~sh
python -m scripts.s3.study_qa
~~~

The effective source digests are `36afd4294147c377e4cac143077c2841e95f901bd815580345a642ef4e0c8f85` for A and `b178d93adc2fbc15d9515acb5a84a5fb555b7ba69bcca62042e3751c004f3cba` for B. To inspect one variant, use a clean disposable checkout and apply **one** patch to the registered source. The cumulative patch already includes all of A.

~~~sh
git apply --check artifacts/v31/public/scale3_s6b.patch
git apply artifacts/v31/public/scale3_s6b.patch
python -m pytest -q tests
~~~

The [public replay](../../../scripts/replay_v3_1.sh) runs on the unmodified checkout. It verifies released evidence. Re-solving requires the matching private pinned source trees, identity witnesses and signed decision files. Raw responses, prompts, working caches and credentials stay outside the publication.
