# Pyxis v3.1 • Where guided calls gain evidence and where they stop

**Study D · S6D22 · 2 January 2027 UTC · Development checkpoints**

**On seven matched Full projects, guided selection recovered 170 more observed pairs with 521 fewer exports than the independent static allocator.** Recall improved by 6.12 percentage points and Witnessed Share by 5.67 points. The advantage appears on all seven projects. The largest project in this subset, Lektor, contributed 104 of those 170 pairs.

**The strongest claim we can make is better selection of useful calls.** Against `-V`, enabling guided verification added 355 observed pairs with no observed losses. Exact and Joint stayed tied. A separate safety audit caught an erroneous exclusion in an older unassisted baseline. The computed-read check eliminated it on replay. The blind evaluation remains sealed.

## 1. What this checkpoint measures

There are 103 native solves from sealed runs in 12 development snapshots, 90 paired comparisons and 186 scored views. Included cells settled without solver exhaustion. This is a cumulative snapshot, including earlier pilots. Do not add these counts to S6D21. The same code and source are used within each matched comparison. Different projects can have different pilot versions. The final single-version, two-mode comparison remains outstanding.

The primary panel takes the **first build in version order for each project** with B, P0, `-V`, independent Allocate and L all scored in Full mode. This is a descriptive retrospective selection rule. It prevents repeating a project or taking its best result. No matched Full panel for Supervisor or Celery existed at this cutoff. Their Library results appear separately.

B is the unassisted baseline. P0 runs the upgraded deterministic solver without model calls or cached votes. `-V` retains earlier model decisions and shared checks while removing the guided verifier queries. Allocate uses independent source rankings at matched budgets without reading the guided site or width mask. L uses the coupled learned choices. Scan enumerates the registered candidate menus and retains other guidance. It is an exhaustive control within that universe.

A hit is a distinct observed production caller–target pair recovered in export. Recall divides hits by observations. Witnessed Share divides hits by all exports, a trace-dependent measure of selectivity. Unobserved exports can still be possible. Exact counts observed pairs supported by the client’s Exact relation. Joint additionally requires corresponding native support. All rates below pool counts.

### Matched Full performance

| Arm | Hits / 2,780 | Exports | Recall | Witnessed Share | Exports per hit | Exact | Joint | Solver CPU s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 1,361 | 4,034 | 48.96% | 33.74% | 2.96 | 1,349 | 1,275 | 266.07 |
| P0 | 2,176 | 5,540 | 78.27% | 39.28% | 2.55 | 1,571 | 1,472 | 766.08 |
| `-V` | 2,244 | 5,472 | 80.72% | 41.01% | 2.44 | 1,571 | 1,473 | 856.90 |
| Allocate | 2,429 | 6,803 | 87.37% | 35.70% | 2.80 | 1,571 | 1,472 | 847.61 |
| **L** | **2,599** | **6,282** | **93.49%** | **41.37%** | **2.42** | **1,571** | **1,473** | **901.76** |

Each entry in the next table is hits / exports. Exact and Joint are L hits only. The compact build suffix follows `pilot` in the [cell receipts](scale3_agile_s6d22_cells.csv).

| Project | Build | Observed | B | P0 | `-V` | Allocate | L | L Exact / Joint |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| PyJWT | 09b | 104 | 84 / 206 | 84 / 214 | 84 / 213 | 93 / 224 | 98 / 228 | 84 / 81 |
| DiskCache | 11x | 303 | 139 / 311 | 265 / 493 | 271 / 462 | 275 / 595 | 288 / 549 | 200 / 199 |
| Arrow | 10a | 170 | 97 / 283 | 131 / 347 | 130 / 334 | 138 / 412 | 148 / 379 | 97 / 96 |
| WTForms | 09c | 248 | 49 / 234 | 145 / 426 | 150 / 422 | 197 / 568 | 215 / 517 | 53 / 34 |
| Lektor | 09c | 1,365 | 646 / 1,670 | 1,051 / 2,332 | 1,100 / 2,359 | 1,207 / 3,109 | 1,311 / 2,837 | 765 / 752 |
| Furl | 10a | 251 | 151 / 233 | 231 / 344 | 231 / 331 | 232 / 353 | 233 / 333 | 178 / 123 |
| Mezzanine | 12a | 339 | 195 / 1,097 | 269 / 1,384 | 278 / 1,351 | 287 / 1,542 | 306 / 1,439 | 194 / 188 |

### Which pairs changed

| L compared with | Hits shared | L only | Control only | Net hits | All added | All dropped | Exact gained / lost | Joint gained / lost |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| B | 1,361 | 1,238 | 0 | +1,238 | 2,298 | 50 | 222 / 0 | 205 / 7 |
| P0 | 2,174 | 425 | 2 | +423 | 938 | 196 | 0 / 0 | 1 / 0 |
| `-V` | 2,244 | 355 | 0 | +355 | 810 | 0 | 0 / 0 | 0 / 0 |
| Allocate | 2,424 | 175 | 5 | +170 | 451 | 972 | 0 / 0 | 1 / 0 |

Of 451 exports unique to L against Allocate, 175 were observed (38.80%). Of 972 unique to Allocate, five were observed (0.51%). The single Joint gain over both static controls was already in `-V`. It earns no incremental VerifyGate credit. Compared with B, seven formerly Joint observations lost that status even though all remained hits. See [paired set differences](scale3_agile_s6d22_pairs.csv).

### Equal budgets and actual work

L and Allocate each received 1,014 base seed slots, 377 base questions, 598 base members and 2,231 supplementary choices. The source ranking can use different sites. Grouping produced 1,953 versus 1,881 supplementary queries. Per-arm workload is the sum of domain attempts, property candidates tested and supplementary choices. Timers are nested. CPU excludes external inference and menu construction.

| Arm | Domain attempts | Property attempts | Supplementary choices | Total work | Contract CPU s | Solver CPU s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| P0 | 937 | 3,683 | 78 | 4,698 | 9.91 | 766.08 |
| `-V` | 871 | 3,683 | 78 | 4,632 | 10.76 | 856.90 |
| Allocate | 904 | 4,112 | 2,231 | 7,247 | 18.79 | 847.61 |
| L | 871 | 4,186 | 2,231 | 7,288 | 21.99 | 901.76 |

The pair advantage came with 41 more executed work units and 54.15 extra solver CPU seconds over Allocate. Both arms executed 219 producer checks. L admitted 95 and found 122 already covered. Allocate admitted 104 and found 113 covered. Both refused two. Admission count by itself would have ranked the arms incorrectly.

## 2. Exhaustive and Library controls

PyJWT, DiskCache, WTForms, Furl and Mezzanine have Scan results on their selected builds. The remaining two Full rows are excluded from both sides of this comparison.

| Arm | Hits / 1,245 | Exports | Recall | Witnessed Share | Exact / Joint | Attempts | Solver CPU s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| L | 1,140 | 3,066 | 91.57% | 37.18% | 709 / 625 | 3,033 | 502.89 |
| Scan | 1,149 | 4,931 | 92.29% | 23.30% | 709 / 625 | 7,202 | 398.08 |

**L saved 57.89% of measured attempts and used 104.81 more solver CPU seconds.** Both performed 611 domain and 1,238 primary property checks. L ran 236 extension checks and supplied 948 choices. Scan ran 1,238 extension checks and supplied 4,115 choices. Its separate property enumeration timer was 4.43 CPU seconds. L spent 57.71 seconds on witness work against 39.51 seconds for Scan. Six of the nine missed pairs were in WTForms, two in Mezzanine and one in Furl. No L-only hit appeared. The speed and recall questions remain open.

| Library project | Build | Control | L hits / exports | Control hits / exports | L only / control only | L Joint / control Joint |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| Supervisor | 15x | Allocate | 785 / 2,606 | 773 / 3,060 | 13 / 1 | 559 / 559 |
| Celery | 09c | Allocate | 2,654 / 6,455 | 2,478 / 7,369 | 184 / 8 | 1,017 / 1,017 |
| Celery | 09c | `-V` | 2,654 / 6,455 | 2,044 / 4,827 | 610 / 0 | 1,017 / 1,017 |
| Celery | 11x | Static11 | 2,698 / 6,541 | 2,676 / 6,546 | 22 / 0 | 1,017 / 1,017 |
| PyJWT | 09b | Allocate | 98 / 221 | 93 / 219 | 5 / 0 | 81 / 81 |

Static11 changes only the implicit operation ranking. Both Celery arms received the same 69 offers in this family and consumed 5,140 total work units. This is a conditional gain. A later Celery Library build, 15x, reached 2,737 of 3,114 observations with 6,351 exports, or 43.10% Witnessed Share. Its B baseline has 1,032 Joint hits. L has 1,017. The 15 losses call for a separate authority audit. Never pool the different Celery builds.

## 3. What stops Exact promotion

In a separate [diagnostic sample](scale3_agile_s6d22_frontier.csv) of one L result per project, seven Full and two Library, there are 3,110 observed exports outside Joint. Of these, 3,031 have a heuristic event and 2,586 have a request-bearing event. Requests can also arise from deterministic checks. A same-name incoming Exact edge exists for 599 of the request-bearing pairs. **Zero carried an allocation identity in that event.** The analyzer must reconstruct authority from the physical host, producer, receiver path and current binding. Removing the request guard alone cannot supply it.

| Project | Outside Joint | Positive event | Request-bearing | Same-name ingress | Allocation in request origin |
| --- | ---: | ---: | ---: | ---: | ---: |
| Supervisor | 226 | 223 | 194 | 36 | 0 |
| PyJWT | 17 | 17 | 14 | 14 | 0 |
| DiskCache | 89 | 88 | 73 | 13 | 0 |
| Arrow | 66 | 61 | 57 | 14 | 0 |
| WTForms | 193 | 191 | 164 | 13 | 0 |
| Lektor | 560 | 540 | 496 | 170 | 0 |
| Celery | 1,720 | 1,682 | 1,460 | 301 | 0 |
| Furl | 110 | 105 | 10 | 5 | 0 |
| Mezzanine | 129 | 124 | 118 | 33 | 0 |

The WTForms self-call probe found matching allocation and receiver facts but also unbounded computed writes. Implicit dispatch stays positive-only when interference remains possible. An incoming edge with a matching spelling may enter a different definition or an unauthenticated external frame. Demand checks must match the active statement, original allocation and current dependencies. They must also revoke stale certificates. No physical call should acquire a stronger grade from proposal provenance alone.

Selected one-family comparisons, using L minus the named control on the same build, show how these smaller changes behave.

| Change | Pilot and matched control | Hit gain / loss | Exports added / dropped | Joint delta |
| --- | --- | ---: | ---: | ---: |
| Implicit ranking | DiskCache 11x vs Static11 | 2 / 0 | 5 / 5 | 0 |
| Receiver review | WTForms 13y vs Pre13 | 6 / 0 | 8 / 10 | 0 |
| Receiver review | Lektor 13y vs Pre13 | 0 / 3 | 13 / 77 | 0 |
| Class table | Lektor 13y vs Pre16 | 1 / 0 | 2 / 0 | 0 |
| Loader | Arrow 13y vs Pre14 | 4 / 0 | 10 / 0 | 0 |
| Literal dispatch | Supervisor 15x vs Pre20 | 1 / 0 | 1 / 0 | 0 |
| Class use | Mezzanine 21x vs Pre21 | 7 / 0 | 18 / 0 | 0 |
| Keyword flow | WTForms 25x vs Pre25 | 1 / 0 | 1 / 0 | 0 |

## 4. Challenge pass and replay

The [one-step review](SCALE3_AGILE_PRODUCER_CHALLENGE.md) revisited 2,938 disputed or alternative options with source context, possible producers and verifier diagnostics. The primary rule added 59 site offers and removed 175. The selection lost 18 observed candidate pairs. An expansion-only rule gained ten and lost none. These [candidate counts](scale3_agile_e24_candidates.csv) precede solver publication. They cannot be counted as new native edges.

| Menu | Offers | Distinct pairs | Observed | Aligned | Gained / lost from prior |
| --- | ---: | ---: | ---: | ---: | ---: |
| Prior | 5,886 | 4,543 | 2,327 | 2,306 | 0 / 0 |
| Reviewed | 5,770 | 4,432 | 2,309 | 2,287 | 10 / 28 |
| Add only | 5,945 | 4,602 | 2,337 | 2,315 | 10 / 0 |
| Veto only | 5,711 | 4,373 | 2,299 | 2,278 | 0 / 28 |
| Independent Allocate | 5,770 | 5,770 | 1,799 | 1,769 | 37 / 565 |
| Independent Hash | 5,770 | 5,189 | 821 | 790 | 301 / 1,807 |
| Scan | 39,647 | 26,298 | 3,508 | 3,478 | 1,181 / 0 |

The observed fraction of distinct proposals rose from 51.22% to 52.10% while recall fell. The addition-only alternative reached 50.78%. Keep the alternatives separate through execution. Another replay restores 74 previously omitted high-confidence registry and callback routes, including 52 in Celery. The [schedule table](scale3_agile_s6d22_schedules.csv) compares 274 original, 348 strong, 359 supported and 382 exhaustive routes and records 33 keyword-flow and 19 field-callback directions. These are opportunities to check, with no native credit assumed.

DeepSeek Flash used high reasoning effort with a 32,768-token limit. Of 1,436 requests, 1,430 returned accepted structured output and six reached the length limit (0.42%). Truncations left the original decision untouched. Inputs totaled 2,247,021 tokens. Output totaled 6,832,333 tokens, including 6,803,103 reasoning tokens. E24’s conservative upper cost is $8.703486636 against a usage estimate of $4.351743318. Cumulative upper charges are $34.327258908 of $50 for discovery and $82.034244990 of $200 overall. Remaining headroom is $15.672741092 and $117.965755010 respectively. Charges are derived from recorded usage, pending invoice reconciliation.

## 5. Safety and retained coverage

These are repeated checks across cells. All-files includes production and is reported separately. The ordinary group includes baselines and split arms. L is a subset. C0 and CL deliberately collapse provenance. An omitted coordinate remains outside the checked denominator.

| View and group | Cells | Closed | Raw flags | Residual | Dead | Checked / omitted | Negatives / false | Expanded checked / omitted | Expanded negatives / false |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Production ordinary | 100 | 29,101 | 12 | 0 | 0 | 50,626 / 11,532 | 0 / 0 | 50,626 / 11,532 | 0 / 0 |
| Production L | 21 | 7,158 | 4 | 0 | 0 | 12,670 / 3,005 | 0 / 0 | 12,670 / 3,005 | 0 / 0 |
| Production collapsed | 3 | 291 | 36 | 32 | 0 | 306 / 12 | 19 / 18 | 306 / 12 | 19 / 18 |
| All ordinary | 81 | 42,013 | 21 | 0 | 0 | 22,338 / 32,020 | 0 / 0 | 47,181 / 7,177 | 227 / 1 |
| All L | 16 | 8,642 | 6 | 0 | 0 | 4,608 / 6,761 | 0 / 0 | 9,817 / 1,552 | 40 / 0 |
| All collapsed | 2 | 1,331 | 78 | 78 | 0 | 204 / 524 | 2 / 2 | 698 / 30 | 6 / 2 |

The [safety strata](scale3_agile_s6d22_strata.csv) preserve raw flags, including external test behavior. The 12 ordinary production flags repeat four PyJWT Library coordinates three times. The 21 all-files flags repeat three Lektor coordinates seven times. The independently reconciled ordinary results contain zero real residual errors or dead exits. No general widening of ordinary functions, imports or attributes was applied.

**Zero primary false silences is vacuous here.** No primary negative survived. The one historical expanded failure belongs to WTForms B in 09c. After accounting for computed reads on a possible receiver, B in 22x, 22y and 25x retained two expanded negatives with zero false silences, against three with one false silence in 09c. The 234 production exports, 49 hits and frame and type digests agree across those B builds. The older failure remains visible in this cumulative archive. Safety controls currently cover only PyJWT.

## 6. Reproduction and next decisions

Run the following offline checks at the root of the milestone checkout. They verify redacted tables, accounting and joins. The evidence package excludes source excerpts, secrets, raw traces, private model responses and working copies of the research engine.

```bash
python -ISB scripts/s3/agile_delivery.py verify 24
python -ISB scripts/s3/agile_coupled_receipts.py verify s6d22
python -ISB scripts/s3/agile_joint_frontier.py verify
python -ISB scripts/s3/agile_checkpoint22.py
```

1. Test independently anchored call proofs and require positive incremental Joint hits against the same upgraded `-V` control. Keep open hosts and interfering writes quarantined.
2. Establish the actual edge gains and losses from review, additions and registry replay using frozen native comparisons. Rebuild independent allocations at each matched budget.
3. Preserve retained coverage and run one common Full and Library engine with all arms on all nine projects. Check real closure errors, false silences, attempt savings and simultaneous recall and Witnessed Share gains over both static controls. Retain any loss against Scan.
4. Keep DynMicro frozen and all 48 blind projects untouched. Final sign-off remains required before unsealing.
