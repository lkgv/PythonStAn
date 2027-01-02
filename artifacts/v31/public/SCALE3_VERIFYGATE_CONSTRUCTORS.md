# Pyxis v3.1 · When is a constructor proof too strict?

**S6D23 follow-up on 2 January 2027 UTC**

These are isolated development experiments. The registered All-9 source, selection policy and outputs remain separate.

**Yes. A literal-only rule lost 38 of 44 valid helper cases.** Checking the actual helper definition, call binding and receiver recovered all 38 in the targeted suite. The broader check also has a cost. In a matched PyJWT pilot the stronger completion requirement moved one observed call from Joint to open support. The call remained visible to clients. The two guided pilots recovered the same 102 of 104 observed pairs with the same 235 exports.

The practical rule is to use separate evidence for the existence of a possible call, the physical identity of its receiver and the successful completion of earlier operations. If an earlier operation may raise and the verifier cannot justify its completion, keep the positive edge open. Do not conclude the callee is unreachable.

## Six native solves on one development project

These are two freshly solved Full builds with three arms each. The lexical variant fixes guard evaluation and Python private-name binding. The completion variant adds constructor, helper, instance layout and local call evidence. Each matched arm used identical input code, observations, offers, refinement roster, role choices and queries. No cell exhausted its budget. No new model request was made.

| Revision | Arm | Hits / 104 | Exports | Recall | Witnessed Share | Client Exact hits | Joint hits | Mono | Real errors / closed |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Lexical | B | 84 | 206 | 80.77% | 40.78% | 84 | 81 | 168 | 0 / 51 |
| Completion | B | 84 | 206 | 80.77% | 40.78% | 84 | 81 | 168 | 0 / 51 |
| Lexical | -V | 88 | 220 | 84.62% | 40.00% | 84 | 81 | 168 | 0 / 68 |
| Completion | -V | 88 | 220 | 84.62% | 40.00% | 84 | 81 | 168 | 0 / 68 |
| Lexical | L | 102 | 235 | 98.08% | 43.40% | 85 | 82 | 168 | 0 / 68 |
| Completion | L | 102 | 235 | 98.08% | 43.40% | 84 | 81 | 168 | 0 / 68 |

- Each guided arm gained 14 observed pairs and lost none against its own `-V`, with 15 extra exports. The net change was +13.46 percentage points in recall and +3.40 points in Witnessed Share. Witnessed Share divides hits by exports and depends on what the tests exercised.
- Joint requires matching native and client Exact evidence at the same caller, target and line before projecting to pairs. The guided increment was +1 with the lexical checker and 0 with the completion checker. The word Exact describes a provenance class in this experiment. A trace hit does not prove every static premise.
- For each matched arm the attempt, admission, type and frame records were identical. The native and exported edge sets were identical for B and `-V`. In L the only difference in each set was the provenance of one call. Guided work stayed at 156 registered units and 238 under extended accounting, including 44 property attempts and two alias checks in the detailed breakdown.
- Every arm reported zero dead exits, zero false silences in 102 checks and zero retained certified negatives. The last number limits the strength of the safety evidence. The raw trace and real type counts coincided. Six single-run CPU observations are available in the CSV. They are insufficient to establish a speed difference.

The [six-way state table](scale3_s6d23_examples/pilot_states.csv) covers 237 different pairs across the pilots, including the two observations missed in all six runs. Each row counts one distinct pattern of support. All 15 additions to each guided graph were absent in its own `-V` graph. Fourteen of those additions were witnessed. In the lexical revision, one of the 14 moved to Joint and 13 had only weak support. All 14 had only weak support under the completion requirement. The three observed pairs with client Exact but no native Exact are initializer targets in every arm. They contribute no Joint credit.

### Why the one call changed

The observed call runs from `PyJWT.decode_complete` to `PyJWS.decode_complete` at line 57 (call statement 4074). The lexical revision labelled it Exact. The completion revision kept it as `HeuristicSeed`. The evidence involves two separate objects.

| Obligation | Physical location in this build | Result of checking it |
|---|---|---|
| Enter the driver | Allocation 16202, call 16207 | A later diagnostic can justify the unused assignment to an ordinary instance. A disjoint class also writes the same name. A read of the field would require a stronger proof. |
| Construct the captured receiver | Allocation 3731, capture 3733, slot 3257 | The constructor invokes an imported, configuration-dependent factory. The available evidence does not establish its return on the required route. |

The later diagnostic rechecked these two prerequisites in isolation. It did not rerun the six cells or recover the Joint point. A static import resolution and a matching class name do not establish a completed constructor. Substituting evidence from the driver would conflate the two instances. The follow-up candidate leaves that route open.

## Diagnosing both directions of error

There are 312 deliberately selected examples. Each example checks a specific expected call at the native and client layers. The blocked column counts paths incorrectly credited with Joint support. The reference is the concrete behavior of small, controlled Python snippets. These stress cases cannot estimate error prevalence in a project.

| Engine | Reachable credited / 150 | Reachable missed | Blocked credited / 162 | Blocked withheld |
|---|---:|---:|---:|---:|
| Registered S6D23 | 112 | 38 | 63 | 99 |
| Lexical | 145 | 5 | 50 | 112 |
| Completion | 150 | 0 | 0 | 162 |
| Follow-up candidate | 150 | 0 | 0 | 162 |
| Refined candidate | 150 | 0 | 0 | 162 |

| Family | Reachable / blocked | Registered credited, reachable / blocked | Candidate credited, reachable / blocked |
|---|---:|---:|---:|
| Prefix guards | 48 / 56 | 36 / 0 | 48 / 0 |
| Class-private bindings | 37 / 42 | 16 / 13 | 37 / 0 |
| Earlier constructor completion | 21 / 27 | 21 / 21 | 21 / 0 |
| Helper call and layout | 44 / 37 | 39 / 29 | 44 / 0 |

An allocation can be present in the IR even if a lookup fails, the initializer raises, or it returns a non-None value. A proof that relies on the completed object needs evidence for that step. Conversely, a helper call in a constructor is often harmless and checkable. A blanket veto throws away useful evidence.

| Helper experiment | Valid credited / 44 | Blocked credited / 37 |
|---|---:|---:|
| Registered or lexical | 39 | 29 |
| Demand literal operands only | 6 | 0 |
| Verify helper bodies and signatures | 39 | 0 |
| Add definition order and revocation | 36 | 0 |
| Support signed literal slot layouts | 41 | 0 |
| Check a clean call operand in a split frame | 44 | 0 |

The completion checker authenticates the definition, argument binding, preceding class layout and physical allocation. When a constructor is analyzed in both ordinary and speculative frames, this proof may consume the ordinary call target for a verified literal body. It cannot import a joined helper result, speculative argument or speculative return. Dependencies must still hold at publication. The experiment grants no new permission to close externally reachable inputs.

In the separate expression checks, the lexical and later variants agreed with the reference on 17,052 defined expressions and withheld proof on 18,216 invalid ones. These 35,268 expression checks yield no additional project hits. They are excluded from the 312 examples.

## Why client Exact and Joint disagree

The client can resolve a constructor **conditional on arriving at a call**. In `call_protocols_proj.py`, `_dunders` maps a class value to `__new__` and `__init__`. The implicit-method projection carries the class value's provenance into the exported hook. A successful lookup identifies the hook. It cannot establish that a particular driver reaches it.

| Revision | Client Exact on 150 reachable | Client Exact on 162 blocked | Joint on 150 reachable | Joint on 162 blocked |
|---|---:|---:|---:|---:|
| Registered | 130 | 110 | 112 | 63 |
| Lexical | 147 | 103 | 145 | 50 |
| Completion and both later candidates | 150 | 69 | 150 | 0 |

All 69 remaining blocked client labels concern exception constructors. They break down into 28 guard cases, 20 private-name cases, nine normal-return cases and 12 helper cases. This is a difference in what the two evidence layers establish. These labels alone neither establish a wrong closed-type claim nor identify a false silence.

I checked that interpretation on all **133 exception-constructor examples** within the 312 cases. The replay follows the call into the actual constructor in CPython, checks the caller's line, and runs each case with demand-based proof search enabled and disabled on both the registered and refined engines. These 532 analyzer runs repeat 133 examples. They do not enlarge the sample.

| Engine and setting | Reached and credited / 64 | Blocked but credited / 69 | Client Exact / 133 |
|---|---:|---:|---:|
| Registered, search disabled | 0 | 0 | 133 |
| Registered, search enabled | 46 | 22 | 133 |
| Refined, search disabled | 0 | 0 | 133 |
| Refined, search enabled | 64 | 0 | 133 |

CPython entered the target constructor in 64 programs. Of the remaining 69, 44 returned early and 25 raised another exception first. In all 532 runs the client projected the same-line implicit hook from a single Exact class candidate, including when its lexical heuristics were explicitly disabled. Native statement credit matched the independent use proof in every case. The unchanged base edge index did not supply this constructor. The effective statement-level graph includes verified call support.

The calibration argues for retaining the conditional target in the call graph and tracking **which invocations have an independently checked route**. Treating every projected constructor as a completed invocation would erase the measured difference. Discarding every projected constructor would also remove valid targets. In a library, other callers can exercise a path that a specific driver misses.

## An independent challenge to the completion checker

| Challenge | Completion | Follow-up candidate | Refined candidate |
|---|---:|---:|---:|
| Successful constructions credited | 16 / 26 | 17 / 26 | 21 / 26 |
| Failing constructions credited | 0 / 60 | 0 / 60 | 0 / 60 |
| Stale receipts surviving deliberate damage | 12 / 18 | 0 / 18 | 0 / 18 |
| Additional unused-store cases credited | 0 / 72 | 24 / 72 | 24 / 72 |

The 18 mutations remove or corrupt the constructed-instance record, the link to the other frame, the statement owner, the caller on a call fact, the clean route or the local value. They are injected after proof creation across three routes. The first four kinds escaped the completion checker. The follow-up checks those dependencies explicitly. This is a test of revocation under injected faults. It does not show that these mutations happened in the registered solves.

Of the nine successful constructions refused by the first follow-up, two had more than one bound receiver, two had field annotations, two reset an abstract-method flag to empty, one used an abstract base metaclass with no pending methods, and two involved class-body deletion or exception cleanup. The refined candidate resolves the first four. The remaining five still require evidence about dynamic class state. The challenge was designed separately and then used for development. It is no longer a held-out comparison.

- **Multiple receivers.** For an already signed literal-returning helper, the verifier now checks a closed ordinary slot containing at most 16 distinct bindings of the same function and demands one binding on the physical receiver. A sibling with the same function name cannot supply it. Three multi-receiver cases passed, including deliberate removal of the selected binding, its clean route and its constructed instance. All six failing sibling controls were refused.
- **Field annotations.** A bare `x: int` writes an annotation and need not create a class member named `x`. The restricted rule matches the AST and annotation-store IR and still checks the actual instance assignment, layout and interference. It correctly credited all 18 supported programs and withheld all 16 that raised, including missing slots and descriptors. It conservatively withheld eight additional valid forms such as a string annotation or `list[int]`. These 42 tests include eager and postponed annotations. They do not establish that a declared type is a runtime fact.

The separate 72-store grid crosses three routes, twelve competing assignments and read versus no read. The later checker accepts eight plain data shapes on each route only when the assignment is unused. It requires disjoint class hierarchies, a verified ordinary instance and a non-intercepting write. It withholds all 36 read cases and all 12 remaining no-read cases. Some withheld cases may be valid. This grid measures the scope of the new permission.

## Scope and reproducibility

The [registered source](https://github.com/lkgv/PythonStAn/tree/e35cd8267653dd0739e19d526ff869b4bb997c84) and [evaluation protocol](https://github.com/lkgv/PythonStAn/blob/e35cd8267653dd0739e19d526ff869b4bb997c84/scripts/s3/coupled9/PROTOCOL.md) were frozen before these diagnostics. No diagnostic result may replace a registered cell. The candidate has not been promoted. The 48 holdouts remain sealed and DynMicro remains frozen.

### Public checks

Run `python -Bm scripts.s3.s6d23_review.examples` with assertions enabled from a Python 3.12 checkout. The [verifier](../../../scripts/s3/s6d23_review/examples.py) checks the [manifest](scale3_s6d23_examples/SHA256SUMS), reassembles each profile by case identity and checks paired credits across revisions. It reads only the following tables.

| Records | Purpose |
|---|---|
| [312 paired examples](scale3_s6d23_examples/cases.csv) | Each case has a reference outcome and separate native, client and Joint flags for five revisions. |
| [81 helper comparisons](scale3_s6d23_examples/helpers.csv) | Four additional revisions on the same helper cases. |
| [532 client projection runs](scale3_s6d23_examples/client.csv) | Four runs per profiled case, linked by the same numeric identity. |
| [Expression checks](scale3_s6d23_examples/expressions.csv) | Defined and invalid finite and nested expressions by revision. |
| [86 challenges](scale3_s6d23_examples/stress.csv) | `OK` means the constructor succeeded on the reference program. Each revision column records whether the verifier credited the downstream call. |
| [18 dependency mutations](scale3_s6d23_examples/revocation.csv) | A one means a stale receipt remained current after the mutation. |
| [72 store checks](scale3_s6d23_examples/stores.csv) | A one in a revision column means the verifier allowed the use. |
| [Six PyJWT cells](scale3_s6d23_examples/pyjwt_full.csv) | Matched outcomes, timings in seconds and commitments to the inputs, engines and results. |

The synthetic examples are selected to isolate language features and include repeated variants. A zero here describes only the tested cases. The validation checks the consistency of the published evidence. Reanalysis of the PyJWT pilots would also require source, adapter inputs and cached selections. The [secondary analysis plan](SCALE3_VERIFYGATE_METHODS.md) describes how the constructor observation informs the separate registered study.

### Local reproduction bundle

The companion experiment archive is versioned separately. Its SHA-256 is `b5467e6890b5d7e95a69e616e7ae6c2c5af243221de1e6e1ebfe0c0a37547c69`. It includes the registered source and four unpromoted alternatives for isolated replay. The registered branch retains the original engine. In an extracted copy, `python -B replay.py` verifies the source manifests, runs each engine in its own process, compares 35 generated files byte for byte and checks the later revisions on the stress cases. Use CPython 3.12, PyYAML, pytest and project test dependencies.

The first combined replay exposed a failed expectation in an earlier test. It required refusal whenever a second allocation existed. We retained that unchanged test with the version that implemented the rule. The refined test checks the selected instance and its source line, tries the other receiver and exercises the limit at 15, 16 and 17 instances. The final archive reproduced 35 files and passed 676 refined and 33 historical tests. Intermediate ablation tables are archived observations. The project solves and their private inputs are excluded.
