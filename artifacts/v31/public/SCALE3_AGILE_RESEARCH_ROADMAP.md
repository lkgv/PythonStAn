# VerifyGate research roadmap

**Pyxis 3.1 · Study D · Development checkpoint S6D12 · 1 January 2027**

The most promising place for a model is choosing **which missing proof to try next**. On the same frozen starting state, guiding three stages of candidate search found 75 additional witnessed pairs across nine projects compared with matched static selection. Replacing only the last ranking stage with a strong source ranker reduced that difference to five. This makes stage attribution central to the study.

The fresh native runs answer a separate question. Across Arrow, Furl and Lektor the added verification pass retained 19 more Joint hits than the deterministic stage, including two previously missing observed calls on Arrow. The first completed full-build enumeration matched every Furl hit. This is early evidence of useful scheduling and physical proof recovery. It does not establish an advantage across unseen projects.

[Design matrix](scale3_agile_matrix.csv) · [Path definitions](scale3_agile_paths.psv) · [Native measurements](scale3_agile_signals_native.csv) · [Candidate accounting](scale3_agile_signals_work.csv) · [Replay measurements](scale3_agile_signals_replay.csv)

## 1. What the next experiment must distinguish

A **nomination** is an option to inspect. A **replay** applies a candidate policy to a common saved state. A **native result** comes from a fresh solver run with independent scoring. An **Exact hit** is a witnessed exported pair with exact support. **Joint** additionally requires a matching raw Exact record at the same caller, target and line. A **span witness** is independent evidence at the original expression, stricter than an endpoint match. Mere acceptance does not establish an additional pair.

1. **Discovery.** Is an absent call in the candidate set at all? Keep a separately costed exhaustive ceiling for every path. Distinguish missing producers, unsupported Python operations, unavailable visits, ambiguity, binding failure, failed publication and overlapping credits.
2. **Selection.** Does the model place a check more usefully? Compare site selection and target selection separately, first matching the number of nominations and then metering actual attempts, including rejected proofs.
3. **Verification.** Would the same dispatch survive without the advice? Hold eligibility, inputs, seed choices, role decisions and deterministic budget constant. Try the same mechanism under static priority, advisory priority and full enumeration.
4. **Recovery.** Does an accepted proof persist through convergence, reach native storage, survive export and match an actual call? Check both new endpoints and strengthening of existing evidence. Admit uncertain positives only into the open layer.
5. **Transfer.** Does it work without test clients, and without the one largest project? Rerun library discovery on library facts. Reserve the untouched projects for a single frozen study.

## 2. Native evidence so far

The table uses the production view of each build. The shared conditional receiver pass stays enabled. Each comparison holds the source, ordered seed decisions, roles, additional receiver questions and observation order fixed. K remains 200. The full-build rows cover 1,786 labels. The library row reuses one project and is reported separately.

| Build and project | Arm | Hits / labels | Exports | Witnessed share | Exact | Joint | Closed | Owners |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Furl full | −V | 221/251 | 319 | 69.28% | 187 | 165 | 65 | 0 |
| Furl full | L | 221/251 | 319 | 69.28% | 196 | 174 | 65 | 14 |
| Furl full | Scan | 221/251 | 319 | 69.28% | 196 | 174 | 65 | 14 |
| Arrow full | −V | 128/170 | 342 | 37.43% | 97 | 96 | 63 | 0 |
| Arrow full | L | 130/170 | 345 | 37.68% | 107 | 106 | 63 | 9 |
| Lektor full | −V | 1161/1365 | 2468 | 47.04% | 765 | 752 | 477 | 1 |
| Lektor full | L | 1161/1365 | 2468 | 47.04% | 765 | 752 | 477 | 1 |
| Furl library | −V | 184/251 | 268 | 68.66% | 107 | 88 | 65 | 0 |
| Furl library | L | 184/251 | 268 | 68.66% | 107 | 88 | 65 | 0 |
| Furl library | Scan | 184/251 | 268 | 68.66% | 107 | 88 | 65 | 0 |

Across the three full-build comparisons, −V matched 1,510 of 1,786 and L matched 1,512. The 19 additional Joint hits split into 10 on Arrow and nine on Furl. Neither measure lost a previously matched pair. All ten rows recorded zero raw type flags, residual errors, dead exits or false silences. Unobserved pairs may still be feasible. Witnessed share equals matched pairs divided by all exports.

**Arrow.** The original property checks admitted nothing in the guided arm. One scoped registry constructor issued exact evidence. Eight dependent registered-field invocations survived. These positive calls preserve openness. The set difference includes downstream consequences and cannot be credited one-for-one to those eight sites. Verify direct and downstream attribution separately.

**Furl.** Fourteen active owners corresponded to nine additional Joint hits. Both L and Scan recovered all 221 witnessed exported pairs already present in −V. No such proof gain survived in the independent library build. This limits any claim about public libraries.

**Lektor.** Both arms tied, despite additional directed checking. Do not count deterministic factory effects as model lift.

### What the checks cost

| Build and project | Arm | First | Second | Nested physical | Registry | Direct | Combined attempts | Property accepts | Contract CPU s | Solver CPU s |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Furl full | −V | 112 | 0 | 0 | 0 | 0 | 112 | 0 | 0.811 | 126.521 |
| Furl full | L | 168 | 114 | 108 | 129 | 0 | 411 | 87 | 7.522 | 180.373 |
| Furl full | Scan | 168 | 168 | 162 | 7485 | 0 | 7821 | 87 | 8.502 | 188.800 |
| Arrow full | −V | 1010 | 0 | 0 | 0 | 2 | 1012 | 0 | 1.241 | 268.650 |
| Arrow full | L | 2022 | 48 | 48 | 48 | 4 | 2122 | 0 | 9.636 | 321.387 |
| Lektor full | −V | 1435 | 0 | 0 | 0 | 30 | 1465 | 0 | 2.469 | 190.704 |
| Lektor full | L | 1435 | 243 | 243 | 291 | 30 | 1999 | 0 | 6.390 | 202.858 |
| Furl library | −V | 92 | 0 | 0 | 0 | 0 | 92 | 0 | 0.290 | 33.486 |
| Furl library | L | 138 | 111 | 103 | 126 | 0 | 375 | 8 | 1.738 | 31.283 |
| Furl library | Scan | 138 | 138 | 130 | 1155 | 0 | 1431 | 8 | 0.882 | 37.769 |

The physical fallback is nested inside the second property check. Combined attempts add separately executed registry and direct-factory checks to the two property stages. Do not add a fallback twice. The [work log](scale3_agile_signals_work.csv) preserves additional inner searches, scanning and coalescing counters. Contract CPU is included in solver work. One timing sample per arm is diagnostic only.

The Furl full build saved 54 property attempts out of 336 (16.1%), or 54 out of 168 (32.1%) when looking only at the second stage. Adding registry checks gives 411 versus 7,821 attempts, down 94.7%. Scan spends 7,485 of those attempts on registry checks, all refused. Rare expensive proofs dominate some runs, so the corresponding solver CPU reduction is just 4.5%. A stronger filtered static control is essential. An incomplete set of controls cannot establish the promotion threshold.

## 3. Controlled nine-project replay

All eight arms reuse one unscored C-L snapshot per project. The 72 replays are complete. They test potential new caller and target pairs outside the C-L export set. The 4,028 baseline hits on 6,716 labels are excluded from each increment. Eligible direct events, implied events and potential downstream paths can overlap. These numbers are **not** native Joint, and do not count library builds or the ongoing disjoint request panel.

| Selection | Nominations | Primary checks | Extra pairs | Witnessed | Share | Guided only | Other only | Net | Replay CPU s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Skip | 0 | 26628 | 1306 | 780 | 59.72% | 621 | 0 | +621 | 49.75 |
| Single | 702 | 26628 | 1445 | 870 | 60.21% | 531 | 0 | +531 | 42.09 |
| First | 5802 | 33737 | 4389 | 1300 | 29.62% | 137 | 36 | +101 | 44.27 |
| Matched | 4206 | 32167 | 3182 | 1326 | 41.67% | 102 | 27 | +75 | 34.45 |
| Before | 4125 | 32032 | 3010 | 1374 | 45.65% | 27 | 0 | +27 | 47.09 |
| Static | 4206 | 32196 | 3097 | 1396 | 45.08% | 7 | 2 | +5 | 46.57 |
| Allocate | 4206 | 32250 | 3111 | 1386 | 44.55% | 18 | 3 | +15 | 43.32 |
| Guided | 4206 | 32217 | 3100 | 1401 | 45.19% | 0 | 0 | +0 | 40.49 |

* **Matched** uses the original static ranks at the model's receiver widths, native family choices and statically reallocated residual checks. **Guided** uses cached receiver ballots, family nominations and residual model routing. All inherit the same earlier C-L solver state.
* **Static** and **Allocate** retain both earlier guided stages. They change only the residual policy. Static keeps the same chosen sites and widths. Allocate redistributes the same project total. These comparisons isolate a smaller effect than replacing all three policies.
* **Before** omits the residual pass. **Skip** uses no optional advice, **Single** keeps singleton family directions, and **First** tests the first alternatives. They have different budgets.
* A primary check counts work in the main transfer engine. Auxiliary passes have their own counters. Equal nomination counts are not equal CPU. Replay time excludes building the shared world, discovery, inference and scoring. All arms retain the same physical event identities within each project.

| Project | C-L hits | Matched extra | Guided extra | Guided only | Matched only | Net | Net vs Allocate | Net vs Static |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 699 | 69 | 71 | 3 | 1 | +2 | +0 | +0 |
| Lektor | 880 | 295 | 312 | 23 | 6 | +17 | +0 | +0 |
| Celery | 1455 | 775 | 818 | 53 | 10 | +43 | +6 | +3 |
| PyJWT | 84 | 2 | 5 | 3 | 0 | +3 | +1 | +1 |
| DiskCache | 241 | 25 | 26 | 1 | 0 | +1 | +1 | +0 |
| Arrow | 108 | 37 | 38 | 4 | 3 | +1 | +0 | +0 |
| WTForms | 106 | 65 | 73 | 14 | 6 | +8 | +7 | +1 |
| Furl | 201 | 33 | 33 | 0 | 0 | +0 | +0 | +0 |
| Mezzanine | 254 | 25 | 25 | 1 | 1 | +0 | +0 | +0 |

Guided wins seven project comparisons and ties two against Matched. Removing Celery leaves +32. An exact two-sided project sign-flip calculation gives 2/128 for this one exploratory contrast. Multiple strategies, repeated use of nine projects and prior development make this a descriptive sensitivity check. Direct attribution still requires matching the advised root and terminal expression. Recheck the contrast with the strongest unassisted static ranker, independent discovery and a fully model-free starting state.

### How prior experiments narrowed the search

| Evidence | Result | Consequence |
|---|---|---|
| [Feedback](SCALE3_C_DIALOGUE_RESULTS.md) | Matched nominations rose from 257 to 275 of 292 | Supply a refutable missing premise to the next turn. A better answer can still die at admission. |
| [Ambiguous class menus](SCALE3_AGILE_FAMILY_RESULTS.md) | 90 vs 89 hits overall, 55 vs 46 after removing previous coverage | Target the uncovered set. Repeat with reversed option labels. |
| [Residual routing](SCALE3_AGILE_FRONTIER_RESULTS.md) | 24 of 31 vs 11 with 81 checks | Test all remaining groups under the [disjoint lock](SCALE3_AGILE_EXTENSION_PLAN.md). |
| [Nested scopes](SCALE3_AGILE_INNER_RESULTS.md) | 78 of 85 vs 56 reallocated and 68 at matched widths | Require the exact nested caller and original expression, then test fresh exports. |
| [Native pilot](SCALE3_AGILE_NATIVE_PILOT.md) | 1,450 vs 1,429 with identical Joint of 873 | Route toward physical producers. Improving optional edges alone cannot meet the proof criterion. |

The panels differ in eligibility, overlap, units and reference denominators. Their gains cannot be added.

## 4. Research map and order of work

The [machine-readable matrix](scale3_agile_matrix.csv) has **12 tracks, 72 paths and 648 project comparisons**. Each path has a named alternative, a screening metric, a counterexample to test, dependencies and an evidence class. There are 41 shared-input replay designs, nine full-build native designs, eight library designs and 14 audits. The matrix is a design space. One row can require several runs or end with no eligible case. Unstarted, failed, excluded, inconclusive and complete are separate states in the execution ledger. No planned row is evidence of a completed run.

| Track | Leading question | Early discriminator | Principal risk |
|---|---|---|---|
| R · Opportunities | Is a producer missing or just unreachable? | Classify every unserved request and try a balanced backwards slice | Mixing two callers |
| P · Physical proofs | Which live state justifies the next method? | Signed registry and fresh-initializer chains | Alias interference, expiry |
| D · Dispatch | Which source operation does the call belong to? | Getter/setter identity, nested scopes, forwarded arguments | Ambiguous names and shadowing |
| O · Implicit calls | Can signed protocol use establish a plain helper? | Operators, item deletion, registered callbacks | Reflected precedence and late binding |
| S · Competition | Could an equally informed static scheduler recover it? | Source-only ranks, occurrence, calibrated fan-out and search curves | Hidden use of guided masks |
| G · Proof search | What is the smallest refutable missing premise? | Typed proof steps with one independent replay | Unknown treated as impossible |
| L · Model advice | Does semantic context add information beyond order? | Paired menus, independent presentation, abstention | Leakage and first-position bias |
| W · Work | Can repeated search be avoided safely? | Versioned producer index with a fresh read on every admission | Stale authority |
| A · Safety | Would the system accept a false path? | Changed bindings, frame changes, stale epochs, malformed directions | Confusing an open event with closure |
| B · Libraries | Does the result survive client removal? | Rebuild discovery from production, preserve external escape | Test-only initialization |
| M · Measurement | How much is attributable and reproducible? | Pair, span and full path with leave-one-project-out checks | Winner selection after scoring |
| I · Integration | Does the combined system add anything over each component? | Matched ablations on a fresh native stack | Synergy counted several times |

### Wave 1 · Identify where a decision can matter

Take an immutable inventory at the same revision. Record the missing edge, live proof sources, signed enclosing definition, checked call shape and alternatives. Keep each direct site and expression until scoring. Count unique project, caller and target triples only after native publication. Test operators, registry lookups, callable instances, decorators, unpacking, getters with shared names, local functions and generator bodies. Tag an impossible shape, unknown premise and missing visit separately.

### Wave 2 · Determine who supplied the useful information

For each proof family, compare one common rule with uniform, source rank, source fan-out, model at the same sites, model with its own allocation, and exhaustive search when feasible. Include a name-and-arity menu as an independent retrieval control. Use fixed prefixes and one choice, half, three-quarter and full eligible budgets, recording ties and rounding. Keep the ordinary deterministic tier within its normal budget. Track search without the model, with cached advice and with fresh advice separately. Keep the inherited decisions identical in each causal contrast and report a fully unassisted comparator as a separate system.

Test a bounded proof language with steps for a live receiver, matching argument, field read, verified constructor, registry choice and terminal bind. A model can supply local identifiers. The native checker reconstructs every step. Only a real contradiction removes that route from the current search. An unknown remains available. One feedback comparison should include an independent second try and equal total inference allowance. Compare the same grammar under deterministic search. Charge every attempted path and invalidation.

### Wave 3 · Validate interactions

Freeze a new source, changeset, control list and budget before fresh paired solves. Cross the successful rules with each other one at a time. Hold the seed and role prefix fixed, remove the adviser, and then remove the verifier. Evaluate full production, full all-files and library production separately. Run scarcity and quarantine controls where the result depends on adaptation. Log settlements, expirations, withdrawals, proof owners, raw and client provenance, heap identity and CPU. Keep a change only when its measured effect exceeds the matched alternative and preserves the evidence boundary. A helpful deterministic mechanism goes into both sides of subsequent advice tests.

### Wave 4 · Independently reproduce and decide

Rebuild from the published checksums, compare all endpoints and inspect every lost Joint hit. The [existing promotion conditions](SCALE3_STUDY_C_PROTOCOL.md) remain conjunctive. They include zero real closure errors, false silences and contradicted normal exits, separate raw mock reporting, safety separation and scarcity or quarantine evidence, at least seven net additional observed exports **and** seven net new Joint pairs on All-9, positive Scale-3 effects with two-hop support, at most half refusal-only among reached matched nominations, competitive quality with at least 20% fewer attempts than Scan, and improved recall and witnessed share over P0 on the required panels. Preserve the registered counter alongside expanded accounting. New mechanisms cannot earn savings by selectively redefining an attempt. The two full-build hits above satisfy only part of one condition.

DynMicro remains frozen. The original signed Study D comparison remains suspended. The USD 200 cap includes previous usage. Current experiments may use only the nine development projects. No partial success, early advantage or number of trials opens the remaining 48.

## 5. Research basis and falsifiable adaptations

These sources motivate experiments. Their benchmark numbers are not comparisons with Pyxis. The articles concerning other languages support hypotheses about search or evidence handling. Python semantics must be checked independently.

| Source and scope | Concrete experiment here | Counterfactual that would change the decision |
|---|---|---|
| [PyCG](https://arxiv.org/abs/2103.00587) and [JARVIS](https://arxiv.org/abs/2305.05949) | R02, S01. Compare assignment reachability with flow-sensitive local origin slices and matched application entry. | If a local overwrite alone resolves the ambiguity, move it into the common engine. |
| [InferCG](https://doi.org/10.1145/3799990), abstract | S02. Independently enumerate permissive name-and-arity choices, then compare filtering and typed witness admission. The new control approximates the published design. | If broad retrieval plus filtering wins at matched cost, attribution belongs to retrieval or filtering. |
| [Precise interprocedural dataflow](https://doi.org/10.1145/199448.199462), [refinement-based points-to analysis](https://doi.org/10.1145/1133981.1134027) and [Boomerang](https://doi.org/10.4230/LIPIcs.ECOOP.2016.22) | R02, P02. Match call and return contexts, refine a specific alias question and replay its producer. | Reject cross-caller paths. Keep the cheap analysis if the extra context changes no decisions. |
| [Python descriptors](https://docs.python.org/3/howto/descriptor.html), [C3 order](https://docs.python.org/3/howto/mro.html), [data model](https://docs.python.org/3/reference/datamodel.html) and [calls](https://docs.python.org/3/reference/expressions.html#calls) | D01–D06, O01–O06. Validate lookup, receiver binding, shadowing and reflected priority on the target interpreter. | Unknown dynamic replacement retains openness. A single hostile legal case vetoes an exclusive rule. |
| [CodeQL data flow](https://codeql.github.com/docs/codeql-language-guides/analyzing-data-flow-in-python/), [mypy hooks](https://mypy.readthedocs.io/en/stable/extending_mypy.html) and [Salsa revision tracking](https://salsa-rs.github.io/salsa/reference/algorithm.html) | R01, P03, W01. Start with local sources, model only checked transformations and revalidate cached dependencies by revision. | A stale producer, new alias or disagreement with dense replay invalidates the optimization. |
| [CEGAR](https://doi.org/10.1007/10722167_15), [program sketching](https://people.csail.mit.edu/asolar/papers/asplos06-final.pdf) and [SyGuS](https://sygus-org.github.io/) | G01–G03. Represent alternatives in a finite language and distinguish explicit refutation from unavailable evidence. | A failed proof search is insufficient to remove a program behavior. No convergence guarantee is assumed. |
| [Lemur](https://arxiv.org/abs/2310.04870), [AutoVerus](https://arxiv.org/abs/2409.13082) and [Clover](https://arxiv.org/abs/2310.17807) | G03, G05. Separate proposal, fault localization, repair and independent verification. Check whether feedback beats a matched second try. | Discard repair if it only increases agreement or cost without improving retained support. |
| [LeanDojo](https://arxiv.org/abs/2306.15626), [DeepSeek-Prover V1.5](https://arxiv.org/abs/2408.08152) and [V2](https://arxiv.org/abs/2504.21801) | G01, G04. Retrieve a few relevant premises, split a long path into subgoals, and measure unique verified states at equal expansions. | If a deterministic traversal visits the same useful states sooner, prefer it. |

## 6. Working in parallel

One coordinator maintains shared locks, accounting and integration. Three active specialist slots can rotate through separate experiments. The experiment matrix is independent of the worker count. Independent model responses count as inference attempts, never as autonomous investigators. Each handoff includes the input hashes, policy, negative fixtures, matched alternative, new and lost sets, all costs, and a recommended next falsification. No specialist can edit a signed cell, view the blind sample or grant proof authority.

Use the dependency graph to assign compatible tasks. A prerequisite means its evidence has been reviewed, even if it yielded a negative result. A negative prerequisite can close the dependent path without a run. The selector below does not run any solver, call a provider or open any data.

```sh
python -m scripts.s3.agile_matrix
python -m scripts.s3.agile_matrix --path O01
python -m scripts.s3.agile_matrix --cleared R01 S01 --stage replay
python -m scripts.s3.agile_matrix --html > VerifyGate.html
```

The [measurement script](../../../scripts/s3/agile_signals.py) can recompute the three signal tables using the original controlled local snapshots. Full paths and source evidence remain local. The [matrix](../../../scripts/s3/agile_matrix.py) rebuilds the design offline without any private inputs. The checkpoint tests validate the paired counts, membership, dependencies and both forms of accounting. The registered final tables remain pending.
