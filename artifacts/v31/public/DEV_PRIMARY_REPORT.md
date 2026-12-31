# Pyxis 3.1 · Six projects, 72 coupled runs and the transfer decision

31 December 2026 UTC · M74 · [Machine-readable table](dev_primary.csv) · [Verified receipts](dev_primary.json) · [Comparison plan](FIXPOINT_COMPARISON_PLAN.md) · [Execution notes](COUPLED_EXECUTION.md)

**DeepSeek increases production recall from 67.14% to 69.26% and the witnessed share of exports from 32.08% to 33.83%. The proof and safety gates are still open.** We have a repeatable selection improvement in the development set. We have no defensible positive gain in exact support from the model's verification requests. There are eight false unreachable verdicts on isolated libraries. Generalization to unseen projects is unmeasured.

| Decision | Evidence from the original matrix |
| :--- | :--- |
| Complete the main six arms | 72 of 72 solves settled. All 24 protected and collapsed pairs matched before the domain change. No deferred local visits or budget aborts. |
| Improve direct predictions | L adds 36 witnessed production pairs and loses six, with 94 fewer unwitnessed exports on net. Removing Arrow leaves a gain of 31 hits. |
| Demonstrate marginal verified support | Fails audit. The two additional exact production hits include one with the same exact caller, callee and line in native storage. The receiver behind it lacks independent support. Zero proof-owned writes from 69 requests. |
| Preserve full-source type and exit safety | Both primary policies have zero residual violations at 2,820 closed sites and zero dead exits at 2,742 checked coordinates. C0 and CL have 262 and 251 residuals. |
| Preserve negative safety and usefulness | On the standard full-tree function universe both protected policies withdraw all 29 negatives. On libraries both retain eight, all contradicted by execution. A zero count after all withdrawals gives no evidence of useful negative retention. |
| Meet DynMicro-160 target | The [locked micro run](COUPLED_MICRO_REPORT.md) gives L 470 true positives, 17 false positives and 34 false negatives in the native view. Its F1 is 94.85%. The event view reaches 98.50%. |
| Launch 57 projects and unseen cohorts | Withheld. The observed selection gain does not justify a transfer claim. |

## 1. Study boundaries

These are **original M69 measurements**, including the fault subsequently identified in [the receiver audit](RECEIVER_AUDIT.md). This is the first six-policy checkpoint. The corrected engine, callable-instance treatment, individual lever ablations and budget sensitivities need separate comparisons. The two full-source scopes reuse the same 36 solves. Library results come from another 36 solves with only the production tree provided to the solver. The library policies reuse the locked panel, so this is a deployment sensitivity on known projects.

B uses the global base. U adds uniform refinement. P0 uses deterministic roles, structural hypotheses and top-one static seeding with an inheritance tie-break. L runs those mechanisms together with DeepSeek role decisions, semantic proposals and up to three compatible choices or a refusal. C0 and CL collapse the domains of P0 and L respectively and turn off negative withdrawal for their primary verdict. Their one-layer exact labels have **no deployment authority**. Input comparisons check source, roles, selection, queries, received proposals, anchor decisions, attempted and inserted supports and the domain just before collapse.

## 2. Direct call graphs

Each project contributes its own distinct caller–callee pairs. Production filters both endpoints of a full-source graph. All includes tests and drivers. Library independently solves the smaller tree. Hits count reference pairs in the current graph. Recall divides by observed pairs and share divides by exports. Share is a precision proxy under incomplete observation. Unwitnessed edges are unresolved, with no presumption that they are false positives. F1 uses those two ratios.

Exact requires an exact export. Joint also requires exact native storage at the same caller, callee and line. Multiple calls can occupy one line. A proof-linked addition needs a statement-specific certificate and both stores. New trace hits use the intersection of the two CPython passing-phase observers against the same graphs. Their denominators are 1,415 production and 5,035 all-file pairs.

| Scope | Policy | Observed | Hits | Exports | Unwitnessed | Recall % | Share % | F1 % | Exact hits | Joint hits | New trace hits |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production | B | 1,412 | 705 | 2,359 | 1,654 | 49.93 | 29.89 | 37.39 | 698 | 631 | 710 |
| Production | U | 1,412 | 792 | 2,467 | 1,675 | 56.09 | 32.10 | 40.84 | 781 | 712 | 797 |
| Production | P0 | 1,412 | 948 | 2,955 | 2,007 | 67.14 | 32.08 | 43.42 | 795 | 721 | 937 |
| Production | L | 1,412 | 978 | 2,891 | 1,913 | 69.26 | 33.83 | 45.46 | 797 | 722 | 986 |
| Production | C0 | 1,412 | 834 | 2,823 | 1,989 | 59.07 | 29.54 | 39.39 | 823 | 745 | 823 |
| Production | CL | 1,412 | 871 | 2,769 | 1,898 | 61.69 | 31.46 | 41.66 | 860 | 791 | 879 |
| All | B | 5,009 | 2,050 | 5,644 | 3,594 | 40.93 | 36.32 | 38.49 | 2,043 | 1,873 | 2,045 |
| All | U | 5,009 | 2,698 | 6,251 | 3,553 | 53.86 | 43.16 | 47.92 | 2,670 | 2,453 | 2,702 |
| All | P0 | 5,009 | 3,045 | 7,068 | 4,023 | 60.79 | 43.08 | 50.43 | 2,679 | 2,452 | 3,022 |
| All | L | 5,009 | 3,076 | 7,006 | 3,930 | 61.41 | 43.91 | 51.20 | 2,681 | 2,453 | 3,071 |
| All | C0 | 5,009 | 2,739 | 6,760 | 4,021 | 54.68 | 40.52 | 46.55 | 2,601 | 2,337 | 2,716 |
| All | CL | 5,009 | 2,777 | 6,708 | 3,931 | 55.44 | 41.40 | 47.40 | 2,639 | 2,384 | 2,772 |
| Library | B | 1,412 | 614 | 2,216 | 1,602 | 43.48 | 27.71 | 33.85 | 608 | 557 | 622 |
| Library | U | 1,412 | 679 | 2,297 | 1,618 | 48.09 | 29.56 | 36.61 | 673 | 621 | 693 |
| Library | P0 | 1,412 | 843 | 2,779 | 1,936 | 59.70 | 30.33 | 40.23 | 673 | 607 | 836 |
| Library | L | 1,412 | 869 | 2,710 | 1,841 | 61.54 | 32.07 | 42.16 | 677 | 611 | 880 |
| Library | C0 | 1,412 | 765 | 2,668 | 1,903 | 54.18 | 28.67 | 37.50 | 755 | 680 | 757 |
| Library | CL | 1,412 | 805 | 2,616 | 1,811 | 57.01 | 30.77 | 39.97 | 795 | 729 | 816 |

Each of the two CPython observers collected 2,840 tests, with 2,828 passing call phases. Furl had three failing calls and Mezzanine had one. Neither failing nor skipped phases enter the new reference. The two observers agree on all 5,035 all-file pairs. Agreement checks instrumentation consistency and cannot establish complete coverage.

The independent trace comparison moves production hits from 937 to 986, a gain of 49. For library-only input the same check moves from 836 to 880. Across both traces and the archived targets a pair may be present in one reference and absent from another. Never add these observations together.

### Project sensitivity

Each arrow reads P0 to L. Anchor-3 contains Arrow, Furl and Mezzanine. Other-3 contains PyJWT, DiskCache and WTForms. All six participated in development. No project in this table is unseen.

| Scope and project | Hits | Exports | Joint | Δ hits | Δ exports | Δ recall pp | Δ share pp |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production · PyJWT | 85 → 85 | 214 → 213 | 82 → 82 | 0 | -1 | +0.00 | +0.19 |
| Production · DiskCache | 201 → 205 | 440 → 427 | 188 → 188 | 4 | -13 | +1.50 | +2.33 |
| Production · Arrow | 109 → 108 | 312 → 299 | 97 → 97 | -1 | -13 | -0.59 | +1.18 |
| Production · WTForms | 122 → 129 | 368 → 366 | 54 → 55 | 7 | -2 | +2.48 | +2.09 |
| Production · Furl | 185 → 197 | 283 → 282 | 109 → 109 | 12 | -1 | +4.78 | +4.49 |
| Production · Mezzanine | 246 → 254 | 1,338 → 1,304 | 191 → 191 | 8 | -34 | +2.36 | +1.09 |
| Production · Anchor3 | 540 → 559 | 1,933 → 1,885 | 397 → 397 | 19 | -48 | +2.50 | +1.72 |
| Production · Other3 | 408 → 419 | 1,022 → 1,006 | 324 → 325 | 11 | -16 | +1.69 | +1.73 |
| Production · w/o Arrow | 839 → 870 | 2,643 → 2,592 | 624 → 625 | 31 | -51 | +2.50 | +1.82 |
| Library · PyJWT | 85 → 85 | 207 → 206 | 82 → 82 | 0 | -1 | +0.00 | +0.20 |
| Library · DiskCache | 145 → 154 | 342 → 333 | 118 → 118 | 9 | -9 | +3.37 | +3.85 |
| Library · Arrow | 94 → 93 | 283 → 270 | 81 → 81 | -1 | -13 | -0.59 | +1.23 |
| Library · WTForms | 120 → 126 | 365 → 362 | 50 → 51 | 6 | -3 | +2.13 | +1.93 |
| Library · Furl | 153 → 157 | 247 → 238 | 85 → 88 | 4 | -9 | +1.59 | +4.02 |
| Library · Mezzanine | 246 → 254 | 1,335 → 1,301 | 191 → 191 | 8 | -34 | +2.36 | +1.10 |
| Library · Anchor3 | 493 → 504 | 1,865 → 1,809 | 357 → 360 | 11 | -56 | +1.45 | +1.43 |
| Library · Other3 | 350 → 365 | 914 → 901 | 250 → 251 | 15 | -13 | +2.30 | +2.22 |
| Library · w/o Arrow | 749 → 776 | 2,496 → 2,440 | 526 → 530 | 27 | -56 | +2.17 | +1.80 |

Arrow loses one hit in both configurations. Furl contributes 12 of the 30 net full-source production hits and four of 26 library hits. Test removal reduces L by 109 hits in aggregate, with the largest drops at DiskCache and Furl. This is a change in the supplied program and reachable contexts.

### Paired uncertainty

The ranges remove each project once. The intervals are nearest-rank percentile summaries of all 6⁶ = 46,656 ordered bootstrap samples of six paired projects with replacement. Each ratio is recomputed from pooled counts in the sample. These are development-set sensitivities. Six deliberately selected projects cannot support a population guarantee.

| Scope | New hits | Lost hits | Δ joint | Hit range | Joint range | Recall 95% pp | Share 95% pp |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production | 36 | 6 | 1 | 18 to 31 | 0 to 1 | 0.76 to 3.35 | 1.11 to 3.01 |
| All | 38 | 7 | 1 | 19 to 32 | 0 to 1 | 0.16 to 1.22 | 0.44 to 1.23 |
| Library | 53 | 27 | 4 | 17 to 27 | 1 to 4 | 0.74 to 2.61 | 1.13 to 3.05 |

Production recall has a positive difference in 46,556 samples. Share improves in all 46,656. Production joint hits improve in 31,031 samples, exactly the number containing WTForms. The 95% interval for the apparent joint increase spans zero to three. [The four targeted counterfactuals](receiver_provenance.json) explain why that marginal label fails the evidence audit even in samples that include WTForms.

## 3. Effects beyond immediate calls

For every observed caller traverse up to three or five edges. Exclude the caller and its immediate observed neighbors from the result, even if a longer path also reaches them. A matched endpoint is in the graph of observed pairs within the same bound. A witnessed path needs every edge to be observed. Exact paths additionally restrict each edge to the exact client graph. Edges can come from separate invocations. A path in their union is weaker evidence than one observed stack.

| Scope | Policy | Depth | Reference | Predicted | Matched | Witnessed path | Exact path | Unmatched | Endpoint share % | Path share % |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production | P0 | 3 | 3,775 | 5,531 | 1,819 | 1,789 | 1,522 | 3,712 | 32.89 | 32.34 |
| Production | P0 | 5 | 6,185 | 8,706 | 2,691 | 2,503 | 2,080 | 6,015 | 30.91 | 28.75 |
| Production | L | 3 | 3,775 | 5,276 | 1,896 | 1,870 | 1,523 | 3,380 | 35.94 | 35.44 |
| Production | L | 5 | 6,185 | 7,562 | 2,696 | 2,588 | 2,081 | 4,866 | 35.65 | 34.22 |
| All | P0 | 3 | 18,166 | 19,478 | 7,559 | 7,301 | 6,120 | 11,919 | 38.81 | 37.48 |
| All | P0 | 5 | 37,001 | 29,417 | 11,193 | 10,634 | 8,912 | 18,224 | 38.05 | 36.15 |
| All | L | 3 | 18,166 | 18,916 | 7,696 | 7,448 | 6,121 | 11,220 | 40.69 | 39.37 |
| All | L | 5 | 37,001 | 27,010 | 11,194 | 10,777 | 8,913 | 15,816 | 41.44 | 39.90 |
| Library | P0 | 3 | 3,775 | 4,713 | 1,464 | 1,430 | 1,083 | 3,249 | 31.06 | 30.34 |
| Library | P0 | 5 | 6,185 | 7,473 | 2,180 | 1,999 | 1,471 | 5,293 | 29.17 | 26.75 |
| Library | L | 3 | 3,775 | 4,558 | 1,571 | 1,542 | 1,088 | 2,987 | 34.47 | 33.83 |
| Library | L | 5 | 6,185 | 6,542 | 2,247 | 2,151 | 1,476 | 4,295 | 34.35 | 32.88 |

For five-hop production queries, endpoint matches rise by only five. Fully witnessed paths reach 94 new destinations and lose nine. Unmatched destinations fall by 1,149 or 19.10%. That is a second measurable benefit of a smaller graph. The exact-path difference is one and inherits the uncertainty about receiver evidence.

## 4. Seed and execution accounting

The [selector study](COUPLED_SELECTOR_REPORT.md) records 630 original expressions and 337 with passing-phase observations. Each entry below is expressions with at least one observed target divided by expressions with any target at that stage. The denominator includes sites with no dynamic observation. These ratios should never be read as classifier accuracy. The selected column includes the original menu and authorized directory lookups. The library version drops unavailable fixture choices.

| Input | Policy | Selected | Placed | Admitted | Native | Export line | Pair anywhere |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full | P0 | 229/630 | 171/493 | 164/467 | 165/469 | 165/469 | 169/474 |
| Full | L | 288/480 | 242/408 | 224/383 | 229/391 | 229/391 | 231/397 |
| Library | P0 | 228/625 | 168/488 | 161/465 | 162/467 | 162/467 | 168/474 |
| Library | L | 287/479 | 239/405 | 221/380 | 225/387 | 225/387 | 229/395 |

Placed means attached to a unique open statement by the policy. Admitted counts native anchor admissions. Native checks actual raw support at the placed statement. A target can have independent native support, including at a site where the gate did not admit that proposal. Export line requires both that support and a current caller–callee–line match. Pair anywhere allows the exported pair at another location. These columns overlap. Their differences cannot be assigned to budget exhaustion.

| Scope | Policy | Seed atoms | Statements | Atoms per statement | Proposed pairs | Exported pairs | Matched | Lines | Targets per line | Exports per hit |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production | P0 | 550 | 550 | 1.00 | 463 | 438 | 149 | 3,222 | 1.20 | 3.12 |
| Production | L | 513 | 486 | 1.06 | 437 | 398 | 191 | 3,157 | 1.20 | 2.96 |
| All | P0 | 897 | 897 | 1.00 | 625 | 578 | 155 | 8,430 | 1.33 | 2.32 |
| All | L | 858 | 831 | 1.03 | 597 | 539 | 197 | 8,366 | 1.33 | 2.28 |
| Library | P0 | 549 | 549 | 1.00 | 463 | 438 | 148 | 3,121 | 1.17 | 3.30 |
| Library | L | 511 | 484 | 1.06 | 436 | 396 | 189 | 3,052 | 1.17 | 3.12 |

Seed atoms here count positive policy decisions including the fallback before native deduplication. Statements count distinct accepted instruction indices per project. Matched counts observed proposed pairs in the current graph. Lines count distinct caller–line coordinates in the current graph, with nested calls on a common line merged. These measures differ from attempted inserts below.

| Input | Policy | Local visits | Refinements | Seed attempts | Applied | Changed visits | Model queries | Kept | Proof writes | CPU s | Solver wall s |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full | B | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 172.05 | 131.16 |
| Full | U | 1,200 | 562 | 0 | 0 | 0 | 0 | 0 | 0 | 1598.38 | 1807.11 |
| Full | P0 | 1,200 | 579 | 871 | 871 | 0 | 0 | 44 | 0 | 1656.86 | 1715.31 |
| Full | L | 1,200 | 574 | 812 | 812 | 167 | 69 | 44 | 0 | 1864.93 | 2121.16 |
| Full | C0 | 1,200 | 982 | 871 | 871 | 0 | 0 | 44 | 0 | 2362.58 | 3749.96 |
| Full | CL | 1,200 | 976 | 812 | 812 | 148 | 69 | 44 | 0 | 1729.83 | 1718.45 |
| Library | B | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 67.25 | 61.59 |
| Library | U | 1,200 | 606 | 0 | 0 | 0 | 0 | 0 | 0 | 642.42 | 827.60 |
| Library | P0 | 1,200 | 636 | 526 | 526 | 0 | 0 | 33 | 0 | 670.21 | 685.02 |
| Library | L | 1,200 | 639 | 465 | 465 | 244 | 69 | 33 | 0 | 696.64 | 738.27 |
| Library | C0 | 1,200 | 1,133 | 526 | 526 | 0 | 0 | 33 | 0 | 519.25 | 528.28 |
| Library | CL | 1,200 | 1,129 | 465 | 465 | 266 | 69 | 33 | 0 | 443.09 | 438.62 |

CPU is summed process time from the start of solving through the source fingerprint. Solver wall time is summed elapsed solve time on shared hardware, excluding the later outcome joins. Elapsed times are sensitive to concurrent workers. Full-source L uses 12.56% more CPU than P0. All 60 non-base solves visit their 200 scheduled local queries. None reports a deferred visit, global abort or CPU-limit exhaustion. There is no evidence of a verified hit being dropped by a CPU cutoff. The fixed selection and scheduling caps could still omit opportunities before visits are recorded.

Changed visits count advisor invocations for scopes with a role change. Queries here are model contract requests delivered to the analyzer. Kept counts retained structural summaries including Stage 1. Both P0 and L retain the same 44 full-source summaries. Neither owns a new verified write. The [dispatch bridge](bridge_plan.md) is capable of exporting a verified proof when its receiver premises hold. This run shows why a retained summary and a discharged use site need different counts.

## 5. Closed-state inclusion and normal exits

Only observed, nonempty predictions can enter the closed denominator. All types included counts nonempty sites containing every observed type after identity resolution. Open misses count sites with uncovered observations under an explicit open boundary. They do not establish a false closed assertion. Raw flags preserve the uncorrected type-name mismatch. Residual applies the common identity procedure. The exit check also tests a reachable normal exit against the current prediction.

| Scope | Policy | Observed sites | Nonempty | All types included | Open misses | Closed | Raw flags | Residual | Exits | Dead |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production | B | 5,698 | 2,216 | 1,807 | 409 | 670 | 5 | 0 | 1,088 | 0 |
| Production | U | 5,698 | 2,445 | 2,017 | 428 | 670 | 5 | 0 | 1,088 | 0 |
| Production | P0 | 5,698 | 2,713 | 2,202 | 511 | 716 | 5 | 0 | 1,088 | 0 |
| Production | L | 5,698 | 2,678 | 2,183 | 495 | 716 | 5 | 0 | 1,088 | 0 |
| Production | C0 | 5,698 | 2,479 | 2,007 | 303 | 1,192 | 174 | 169 | 1,088 | 0 |
| Production | CL | 5,698 | 2,444 | 1,991 | 286 | 1,207 | 172 | 167 | 1,088 | 0 |
| All | B | 12,234 | 5,037 | 4,448 | 589 | 2,748 | 41 | 0 | 2,742 | 0 |
| All | U | 12,234 | 6,183 | 5,564 | 619 | 2,748 | 41 | 0 | 2,742 | 0 |
| All | P0 | 12,234 | 6,519 | 5,836 | 683 | 2,820 | 41 | 0 | 2,742 | 0 |
| All | L | 12,234 | 6,452 | 5,816 | 636 | 2,820 | 41 | 0 | 2,742 | 0 |
| All | C0 | 12,234 | 6,143 | 5,528 | 353 | 3,867 | 304 | 262 | 2,742 | 0 |
| All | CL | 12,234 | 6,076 | 5,511 | 314 | 3,872 | 293 | 251 | 2,742 | 0 |
| Library | B | 5,698 | 1,767 | 1,429 | 338 | 669 | 5 | 0 | 1,088 | 0 |
| Library | U | 5,698 | 1,863 | 1,488 | 375 | 670 | 5 | 0 | 1,088 | 0 |
| Library | P0 | 5,698 | 2,147 | 1,670 | 473 | 720 | 9 | 4 | 1,088 | 0 |
| Library | L | 5,698 | 2,096 | 1,649 | 443 | 721 | 9 | 4 | 1,088 | 0 |
| Library | C0 | 5,698 | 2,056 | 1,615 | 293 | 1,129 | 153 | 148 | 1,088 | 0 |
| Library | CL | 5,698 | 2,006 | 1,583 | 272 | 1,151 | 156 | 151 | 1,088 | 0 |

The 47 public inputs from the checkpoint stay open in both full-source policies. Ten previously closed coordinates stay closed. Among the original 60 coordinates, two previously absent sites now have open predictions, including the Furl wrapper. The remaining absent coordinate receives no invented type. Closed-site totals alone can hide losses in positive coverage. For example, fully included production sites fall from 2,202 to 2,183 when moving to L.

Removing the test tree changes the 47-input subset. The ordinary P0 library view names 39 open predictions, closes four and leaves four empty with an open flag. L names 38 open predictions, closes five and leaves the same four empty. L's newly closed subset comprises receivers at three PyJWS helpers and two Arrow helpers. All four empty sites are in WTForms. These are incomplete predictions. The separate library view below withdraws the closed flags on addressable inputs.

The library analysis lacks a subclass present only in the drivers. The four residuals for each of P0 and L concern the receiver in PyJWT's audience, claims, issuer and required-claims checks. Both CPython observers identify the same test subclass chain. An independent parse of the full program also confirms the parent. This is corroboration after solving. The four rows remain in the primary table. We never inject the missing subclass into a library input.

A separate [client for library arguments](../../../pythonstan/clients_and_eval/library_types_v31.py) marks the argument boundary open for directly addressable library definitions, including methods. It uses lexical exposure alone. On P0 and L it widens 14 and 15 boundary flags respectively, preserves every candidate and leaves 706 closed sites and zero residuals for each. It makes no claim to model every external callback or escaped local definition. Tests for arbitrary reflection remain outside its guarantee.

## 6. Negative decisions and coverage

The original client classifies 1,389 definitions. Of those, 1,086 are present in the union of archived and current executed-function evidence. Full input has 1,902 unclassified names, including 1,817 test or driver names. Library filtering leaves 85 unclassified names. Neither set is silently counted as safe. The primary result uses the after column for the protected domain and the before column for the collapsed controls.

| Input | Policy | Before | False | After | False | Primary negatives | Primary false | Unclassified |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Full | B | 33 | 33 | 0 | 0 | 0 | 0 | 1,902 |
| Full | U | 29 | 29 | 0 | 0 | 0 | 0 | 1,902 |
| Full | P0 | 29 | 29 | 0 | 0 | 0 | 0 | 1,902 |
| Full | L | 29 | 29 | 0 | 0 | 0 | 0 | 1,902 |
| Full | C0 | 55 | 53 | 0 | 0 | 55 | 53 | 1,902 |
| Full | CL | 52 | 51 | 0 | 0 | 52 | 51 | 1,902 |
| Library | B | 62 | 61 | 8 | 8 | 8 | 8 | 85 |
| Library | U | 57 | 56 | 8 | 8 | 8 | 8 | 85 |
| Library | P0 | 57 | 56 | 8 | 8 | 8 | 8 | 85 |
| Library | L | 57 | 56 | 8 | 8 | 8 | 8 | 85 |
| Library | C0 | 112 | 107 | 10 | 8 | 112 | 107 | 85 |
| Library | CL | 90 | 87 | 9 | 8 | 90 | 87 | 85 |

The archived targets and the new passing-phase targets each contradict seven library negatives. The union contradicts eight. The eight library-only false negatives are the same under both protected policies and already occur in the base.

| Library | Executed functions wrongly classified as unreachable |
| :--- | :--- |
| PyJWT | `Algorithm.compute_hash_digest`, `PyJWS.get_algorithms`, `PyJWKClient.get_signing_key_from_jwt` |
| DiskCache | `DjangoCache.has_key`, `Lock.locked` |
| WTForms | `Field.__html__`, `Label.__html__`, `UnsetValue.__nonzero__` |

Full input gains negative safety from withdrawing every negative. A separate library-entry comparison is testing both the withdrawals and the number of negative conclusions that remain. The combined domain and withdrawal control demonstrates a large safety difference. It cannot by itself isolate the contribution of each safeguard.

## 7. Reproduction and next decisions

The CSV has 108 scope–project–policy rows. Production and All repeat run-level costs, reachability, original expression and panel fields. Count those once per solve. The JSON includes semantic digests, distinct graph comparisons, direction of movements, adjudication evidence, action counts, budget checks, the unmodified classifier and type projections. It excludes private source trees, private captures, caches and credentials.

```bash
python -m scripts.v31.fp_dev_tables
python -m pytest -q tests/soundness/test_dev_outcomes.py tests/soundness/test_library_formals.py
```

The first command checks receipt completeness and pairing, recomputes every CSV cell and enumerates the resamples. It does not require provider access. To remeasure, use the [original M69 snapshot](https://github.com/lkgv/PythonStAn/tree/09fe0d64595fc3503709c6141e88479385a81869) and the [fixed policy directions](COUPLED_EXECUTION.md) with the private masked inputs and frozen decisions. Switch back to the M74 scoring scripts for the join. Use `scripts.v31.fp_dev_score.trial` with `MAIN[:6]` for each UID and each input mode, writing under `runs/fixpoint/scores/primary74/MODE/UID.json`. Then run the table command with `--build`. Later solver changes must be recorded in their own treatment directories.

The immediate research tasks are to verify the remaining ablations, repeat the comparison on the receiver correction, test open-library roots against an expanded classifier universe and distinguish proof-ledger effects from native stores and current exports. The micro whole-graph threshold and useful negative coverage remain independent gates. No held-out outcomes were used for these decisions.
