# Pyxis 3.1 · What improved and what can be attributed to VerifyGate?

**S6D19 development checkpoint · 1 January 2027, 17:51 UTC · Full builds only**

**5,725 of 6,716 production pairs recovered.** The last guided arm from S6D15 added 716 observed pairs over the nine-project pilot reported at S6D18. The eight matched static runs available here show a smaller and more informative advantage. Guidance added 48 observed pairs, lost 14 and emitted 57 fewer pairs overall. Exact and Joint membership were identical on these eight projects. The evidence supports a gain in selecting positive edges. The separate contribution to independently verified call support remains unresolved.

This report preserves the exploratory engine as run. Synthetic tests subsequently found weaknesses in its Exact attribution, including a client-side descriptor projection. The repaired engine requires fresh measurements. All 48 blind projects remain sealed. DynMicro tuning stays frozen.

## 1. Three archived points on the same nine projects

| Full build | Hits | Exports | Recall | Witnessed share | Exact hits | Joint | Missed |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Study C guided | 4,028 | 10,911 | 59.98% | 36.92% | 3,300 | 3,101 | 2,688 |
| S6D18 guided comparison | 5,009 | 13,264 | 74.58% | 37.76% | 3,314 | 3,160 | 1,707 |
| S6D15 guided prototype | 5,725 | 15,006 | 85.24% | 38.15% | 3,486 | 3,333 | 991 |

* Against Study C, S6D15 gained **1,697 observed exports, 186 Exact hits and 232 Joint pairs**. No previously witnessed member of those three sets was lost. These runs include cumulative changes in the analyzer and in candidate selection. They do not isolate model value.
* Against the earlier guided S6D18 comparison, S6D15 gained **716 observed exports, 172 Exact hits and 173 Joint pairs**, again with zero paired losses. This raises recall by 10.66 percentage points and witnessed share by 0.39 points. The net export increase was 1,742. Its ratio of additional hits to net exports was 41.10%.
* The projects are a fixed development set. Recall is observed hits divided by aligned observed production pairs. Witnessed share is hits divided by exported production pairs. An unobserved export can be valid. Exact hits require an independently supported client edge. Joint requires a common Exact caller, target and source line in native and client views, then a witnessed pair after projection. Joint gains can exceed Exact gains when the client already had Exact support.
* S6D15 is the experiment identifier. S6D18 and S6D19 denote reporting checkpoints. The S6D15 guided arm finished after the earlier checkpoint.

### Per project

| Full build | Hits | Exports | Recall | Witnessed share | Exact hits | Joint | Missed | New hits | New Joint | Closed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Supervisor | 777 | 2,694 | 94.53% | 28.84% | 587 | 561 | 45 | 13 | 0 | 673 |
| PyJWT | 89 | 218 | 85.58% | 40.83% | 84 | 81 | 15 | 3 | 0 | 68 |
| DiskCache | 279 | 496 | 92.08% | 56.25% | 202 | 202 | 24 | 30 | 0 | 169 |
| Arrow | 148 | 377 | 87.06% | 39.26% | 107 | 106 | 22 | 20 | 10 | 63 |
| WTForms | 181 | 479 | 72.98% | 37.79% | 53 | 34 | 67 | 52 | 0 | 146 |
| Lektor | 1,265 | 2,765 | 92.67% | 45.75% | 765 | 752 | 100 | 122 | 125 | 477 |
| Celery | 2,467 | 6,234 | 79.22% | 39.57% | 1,298 | 1,233 | 647 | 445 | 29 | 1232 |
| Furl | 234 | 334 | 93.23% | 70.06% | 196 | 174 | 17 | 13 | 9 | 65 |
| Mezzanine | 285 | 1,409 | 84.07% | 20.23% | 194 | 190 | 54 | 18 | 0 | 191 |

Celery contributed 62.15% of the net observed gain. Lektor contributed 72.25% of the Joint gain. Celery, Lektor and WTForms together still account for 814 of 991 missed observed pairs. This makes it especially important to check the results without the largest project.

## 2. What guidance changed in the matched comparison

The next two tables exclude Celery from both sides because its matched result was pending at the cut. Both arms inherit earlier advice. The matched static selector shares the site's mask and widths. This comparison tests ordering conditional on those inputs. It does not answer the question of how well an independently budgeted source selector would perform.

| Full build | Hits | Exports | Recall | Witnessed share | Exact hits | Joint | Missed |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Matched static | 3,224 | 8,829 | 89.51% | 36.52% | 2,188 | 2,100 | 378 |
| Guided | 3,258 | 8,772 | 90.45% | 37.14% | 2,188 | 2,100 | 344 |

| Project | Static hits | Guided hits | Won | Lost | Export change | Static Joint | Guided Joint |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Supervisor | 774 | 777 | 4 | 1 | 8 | 561 | 561 |
| PyJWT | 86 | 89 | 3 | 0 | 0 | 81 | 81 |
| DiskCache | 277 | 279 | 2 | 0 | -41 | 202 | 202 |
| Arrow | 147 | 148 | 4 | 3 | -2 | 106 | 106 |
| WTForms | 176 | 181 | 10 | 5 | 0 | 34 | 34 |
| Lektor | 1247 | 1265 | 22 | 4 | -6 | 752 | 752 |
| Furl | 234 | 234 | 0 | 0 | -9 | 174 | 174 |
| Mezzanine | 283 | 285 | 3 | 1 | -7 | 190 | 190 |

The paired change is **+34 hits** on 3,602 labels, **+0.94 pp recall** and **+0.62 pp witnessed share**. The matched candidate order changed no observed Exact or Joint member. An independent Allocate arm and a fully model-free P0 are still required.

## 3. Cost and safety denominators

| Full build | Property checks | Admitted | Proof writes | Property CPU s | Contract CPU s | Solver CPU s | Process CPU s |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Study C guided | 10774 | 13 | 162 | 12.52 | 42.10 | 1772.33 | 1980.75 |
| S6D18 guided comparison | 10774 | 13 | 162 | 17.73 | 59.04 | 2157.31 | 2417.98 |
| S6D15 guided prototype | 12462 | 97 | 186 | 30.75 | 63.89 | 1923.54 | 2141.29 |

The counts cover the named property counters. Additional channels and their indices require separate accounting. CPU counters may overlap. Each reported number sums a single execution per project on a shared host. For the last guided arm all 1,800 scheduled entries were visited and there were 0 deadline events. These timings carry no speedup claim.

| Scope | Labels | Hits | Closed | Raw flags | Real errors | Dead exits | Negatives | False silences |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Production | 6716 | 5725 | 3084 | 0 | 0 | 0 | 0 | 0 |
| All files | 23349 | 14056 | 10926 | 3 | 0 | 0 | 0 | 0 |

The three raw flags concern the receiver of DummyUpstreamRepo.count_commits, iter_files and ls_files in the same test module. The trace used test_publisher and the analyzer used tests.test_publisher. All three point to the same file-backed owner. None required a mock exception or a more permissive closure rule. There were zero raw production flags. No negative claim survived in these Full runs. **The zero false-silence count therefore gives no positive evidence for negative certification.** The Library controls must report retention and exercised negatives.

### Checks independent of the project traces

* A04 adversarial scenarios exposed competing writes through unbound methods, reassignments and shared descendants. A stricter eligibility check reduced 59 supplemental Exact records to 20 in the synthetic audit. The affected alternatives remain positive when supported.
* A 55-variant descriptor audit found two independently projected Exact candidates after their raw proofs were downgraded. The client repair preserved all 292 raw records and all 281 client locations, and retained weak candidates at both sites. Its focused suite passed 93 checks. A separate frozen pre-client-repair pilot passed 1,395 tests. These test sets overlap.
* A constructor-copy audit identified one rejected proof in Lektor that changed 125 Joint pairs. File-backed local class lookup and base-binding checks are under native retest. The effect is reported separately from candidate guidance.

## 4. New high-effort DeepSeek experiments

| Discovery cycle | Calls | Normal stops | Invalid | Abstain | Picked cards | Selected routes | Input tokens | Output tokens | Peak output | Peak USD |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| E1 · receiver sketches | 274 | 274 | 21 | 94 | 159 | 252 | 320,680 | 886,877 | 20,190 | 1.139194320 |
| E2 · registry and callbacks | 89 | 89 | 0 | 3 | 86 | 117 | 156,971 | 320,739 | 25,522 | 0.427688052 |

High-effort thinking was enabled with a 32,768-token allowance. Both cycles used structured JSON and explicit abstention. No reply hit the length cap. E1 rejected 20 inconsistent root or terminal references and one invalid bridge. E2 switched to finite route addresses. Every selected address must be reconstructed from signed source and IR with a native binding check. Direction alone supplies no proof authority.

The 363 calls have an estimated charge of **$0.783441186** and a peak-rate budget charge of **$1.566882372**. The estimates come from token receipts and the configured time-of-day tariff. Including the earlier conservative reserve, cumulative spend is bounded by **$49.273868454**. The discovery allowance has **$48.433117628** left under its $50 ceiling and **$150.726131546** remains under the inclusive $200 ceiling.

### E1 native countercheck

| Project | No new channel | Model | Allocate | Scan | Hits in each arm | Joint in each arm |
| --- | --- | --- | --- | --- | --- | --- |
| WTForms | 477 | 483 | 483 | 516 | 180 | 29 |
| Lektor | 2736 | 2738 | 2746 | 2794 | 1262 | 627 |

The four treatment columns show total exports. On these two projects, the model made 85 named attempts and added eight exports. None were newly witnessed. Allocate added 16 exports and Scan added 97, also with zero newly witnessed. The full solver already covered many attractive nominations. This motivates asking whether a missing upstream invocation can be proved before spending effort on a terminal name.

### E2 source screen and active native retest

The source screen generated 281 preliminary records. It excluded 49 unknown packs, three foreign paths, one unresolved identity and 16 class-only endpoints. The remaining 212 alternatives spanned 139 physical sites. The guided arm selected 117 routes, with 29 choices outside the project-budgeted allocator. The allocator received neither chosen positions nor per-site widths. The selected count is 44.81% lower than the exhaustive menu. That difference measures named requests only. Scanning and native binding can dominate CPU. Four native arms across nine projects are running.

## 5. Next decisions

1. Replay caller-specific argument packets backward through up to three producer calls. Test wrong arities, mismatched keyword sets, escaped packs, stale aliases and cross-caller mixing. Every inferred route remains conditional until the complete authority check succeeds.
2. Check delayed construction, component registries, callable objects and dynamically built classes with independent structural evidence. Measure the incremental contribution after all shared deterministic improvements.
3. Keep the historical 63-run archive separate. Consolidate only mechanisms that withstand independent checks. Rerun P0, NoV, −V, guided L, mask-free Allocate, exhaustive Scan and both collapsed controls under the same engine in Full and Library builds.
4. Require zero real closure errors, zero false silences, positive Joint lift over −V, at least 20% fewer attempts than Scan and recall and witnessed-share gains over both model-free controls. Blind evaluation stays locked pending final sign-off.

## Reproduction boundaries

The companion CSV contains 35 receipt-checked runs, including the input, coordinate, label and native output digests. The audit recomputed all 35 native digests and all 105 witnessed sets and required coordinate equality within each project. The directed differences on each comparison row are relative to the last guided run. All summary totals are pooled counts.

* CSV SHA-256 `4bf37dce82ccd8b2ad911604b30c8fea6bdecdf9ad670484fdbf572996030890`
* E1 direction manifest `a986bf83cb955bf3faca4725dcccd38ef170d65bf69b7434dda9f0142f67ffda`
* E2 direction manifest `7f1ffc692da8d111d28fb6c3500939f3a128b8d85b20160075c261dc7f3eddb7`

No source snippets, raw model replies, keys, trace files or test payloads are distributed with this report.
