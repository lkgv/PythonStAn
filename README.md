# Pyxis 3.1 · research milestones

This branch continues [Pyxis 3](https://github.com/lkgv/PythonStAn/tree/pyxis-3) and [Pyxis 2](https://github.com/lkgv/PythonStAn/tree/pyxis-2). It starts from the December 26 source and the recovered Offline Wave. The original e39fe192 build, treatment lock and 30-site panel were missing after a workspace change. Every measurement below is a new result.

## Study D · All-9 final scores, promotion on hold

The [final report](artifacts/v31/public/SCALE3_VERIFYGATE_RESULTS.md) and [49 statistical tables](artifacts/v31/public/SCALE3_VERIFYGATE_APPENDIX.md) cover all 216 registered solves. Against mask-free Allocate, L gained 405 observed exports in Full and 433 in Library while reducing exports by 1,899 and 1,971. Against the matched −V arm, Joint improved by one in Full and tied in Library. L had zero real closed-type errors, zero witnessed false silences and zero retained certified negatives in both builds.

**Strict review failed.** The positive Library Joint criterion was missed. OpenScan also lost two unwitnessed client Exact exports on Supervisor in both builds. The [manifest](artifacts/v31/public/scale3_s6d23/manifest.json) and [isolation audit](artifacts/v31/public/scale3_s6d23_isolation.csv) preserve both failures. The original strict checker stops on the missing panel commitments. No engine or checker changes were made. The 48 blind projects remain sealed.

## Study D · When should a proof stay open?

The [constructor audit](artifacts/v31/public/SCALE3_VERIFYGATE_CONSTRUCTORS.md) separates conditional target discovery from a completed receiver construction. On 312 targeted programs the registered engine credited 112 of 150 reachable and 63 of 162 blocked routes. An experimental revision credited 150 and zero, respectively. The six PyJWT pilot solves show the tradeoff. A stronger proof requirement moved one observed guided call out of Joint while preserving all 102 observed exports. The [four secondary analyses](artifacts/v31/public/SCALE3_VERIFYGATE_METHODS.md) were specified after the pilots and before All-9 scoring. The experimental variants have no effect on the registration.

## Study D · Single-engine evaluation

The [S6D23 registration](artifacts/v31/public/SCALE3_VERIFYGATE_REGISTRATION.md) fixes 216 All-9 cells on a shared solver. The preflight found a working receiver proof in PyJWT and identified a guard that rejected reachable calls. The original seven Full and two Library project samples remain historical controls. The [protocol](scripts/s3/coupled9/PROTOCOL.md) separates property and receiver checks from open expansion. Use `python -ISB scripts/s3/check_s6d23.py --source` at this revision to verify the registration. The 48 blind projects remain sealed.

## Study D · Matched static controls and the remaining Joint gap

The [S6D22 report](artifacts/v31/public/SCALE3_AGILE_JOINT_FRONTIER.md) covers 103 cumulative solves and 90 comparisons. On the first matched Full comparison for seven projects, guided selection recovered 2,599 of 2,780 observations with 6,282 exports. Independent Allocate recovered 2,429 in 6,803 exports. Both guided arms tied at 1,473 observed Joint pairs with and without the verifier proposals. On five matched projects the guided arm saved 57.89% of counted attempts and lost nine hits against exhaustive Scan. DynMicro is frozen and all blind inputs are sealed.

The [selection audit](scripts/s3/agile_checkpoint22.py) and [frontier audit](scripts/s3/agile_joint_frontier.py) read only the public evidence tables. The coupled audit accepts `verify s6d22`. The spending audit accepts `verify 24`.

## Study D · Conditional gains and coupled controls

The [S6D21 report](artifacts/v31/public/SCALE3_AGILE_CONVERGENCE_PROGRESS.md) completes the nine-project receiver study. Guidance recovered 5,766 of 6,716 observations in 14,415 exports. An equal-budget static allocator recovered 5,472 in 14,799 exports with earlier advice held constant. Both arms had identical Exact and Joint sets. Separately, the first four coupled Full comparisons against a fully static allocator gained 128 pairs and removed 339 exports overall. Development continues with the blind campaign sealed.

The [versioned native audit](scripts/s3/agile_native_series.py) and [coupled arm audit](scripts/s3/agile_coupled_receipts.py) accept `verify s6d21`. The [proposal and spending audit](scripts/s3/agile_delivery.py) accepts `verify 15`.

## Study D · Cross-use reasoning and ordered properties

The [S6D20 report](artifacts/v31/public/SCALE3_AGILE_CROSSUSE_RESULTS.md) covers 56 fresh exploratory cells, 144 candidate-selection records and all nine historical matched controls. On the first four matched Full projects, cross-use guidance gained 122 observed pairs, lost ten and emitted 218 fewer pairs than the static allocator. Exact and Joint sets stayed identical. Roles and earlier advice were shared. Independent system controls, nonempty negative coverage and the blind evaluation remain outstanding.

The [public audit](scripts/s3/agile_crossuse_audit.py) checks 1,849 paid attempts and these exploratory measurements. The [set comparison](scripts/s3/agile_crossuse_pairs.py) records matched additions and losses. Run both with `verify`. The experimental engine remains separate during testing.

## Study D · Testing the sources of multi-hop gains

The [S6D19 report](artifacts/v31/public/SCALE3_AGILE_DEVELOPMENT_STATUS.md) covers a nine-project guided prototype and the eight matched controls available at the checkpoint. The guided arm gained 716 observed pairs and 173 Joint pairs over the previous guided comparison. On the matched eight, guidance gained 48 observed exports and lost 14, with identical Joint membership. Subsequent counterexamples motivated tighter interference and descriptor checks. Full builds retained no negatives. A fresh independent comparison is pending, and the 48 holdouts remain sealed.

The [35-row receipt table](artifacts/v31/public/scale3_agile_development_status.csv) covers the historical runs. Run `python -ISB scripts/s3/agile_residual_audit.py` to check agreement of inputs, paired counts and the two new cost ledgers. The [receiver](artifacts/v31/public/SCALE3_AGILE_SKETCH_PLAN.md) and [producer](artifacts/v31/public/SCALE3_AGILE_PRODUCER_PLAN.md) plans use 32,768-token high-effort inference with compact structured replies.

## Study D · Native results across nine projects

The [comparison and audit](artifacts/v31/public/SCALE3_AGILE_NINE_CHECKPOINT.md) separates guidance from shared engine gains. [Guided receiver selection](artifacts/v31/public/SCALE3_AGILE_NATIVE_NINE.md) gained 79 observed exports and lost 27 against matched ranking with 76 fewer exports. Both had 3,160 observed Joint pairs. [Field and registry verification](artifacts/v31/public/SCALE3_AGILE_CONTRACT_RESULTS.md) matched enumeration with 93.64% fewer checks in full builds and 88.10% fewer in library builds on three projects. Study D remains exploratory and all 48 blind projects remain sealed. The candidate-order experiment stopped after the first 400 paid attempts.

## Study D · Independent dispatch and position controls

The [library protocol](artifacts/v31/public/SCALE3_AGILE_PAIRED_PLAN.md) commits both orientations of the full ambiguous population before inference. All 43,652 production options were generated and screened independently of model choices and outcome labels. The 5,963 paired blocks need 11,698 distinct requests after identical prompts are shared. The ordinary static comparator has the same number of opportunities. Budgeted selection is compared separately.

## Study D · Remaining receiver operations

The [3,770-operation replication](artifacts/v31/public/SCALE3_AGILE_EXTENSION_RESULTS.md) yielded 183 observed nominations at 665 choices against 150 at matched sites and 91 with project-level static allocation. The [31-policy comparison](artifacts/v31/public/SCALE3_AGILE_RULE_RESULTS.md) showed 124 with a shared decision rule against 74 with the same coefficients and local responses removed. The direct per-operation recommendations performed best. The native comparison measures whether those nominations produce more witnessed calls and Joint proofs.

## Study D · Full-system comparison

The [coupled design](artifacts/v31/public/SCALE3_AGILE_COUPLED_PLAN.md) commits 63 new development cells, the five routing stages and an independent operator ablation. All 108 ranking-design replies decoded, and the 1,116 project, rule and quota schedules were frozen before joining outcomes. This checkpoint reports input commitments and costs.

## Study D · Library repair and native integration

[Native comparisons](artifacts/v31/public/SCALE3_AGILE_INTEGRATION.md) on two development projects recovered 268 of 352 production pairs, 11 more than matched selection and two more than the strongest final-stage source rule. Joint stayed at 115. In the separate Furl library build, resolving accessor identity and lexical dispatch restored 17 missing pairs. Both selectors reached 226, with nine fewer guided exports.

## Study D · Independent rule design

The [rule synthesis design](artifacts/v31/public/SCALE3_AGILE_RULE_PLAN.md) commits 108 anonymous structural requests and 31 ranking policies before the disjoint continuation is scored. Each project's own designs are excluded during evaluation on that project. The original continuation and native decisions remain independent.

## Study D · Research matrix

The [research roadmap](artifacts/v31/public/SCALE3_AGILE_RESEARCH_ROADMAP.md) distinguishes nomination coverage, native effects and stronger static controls. Review the [648 design cells](artifacts/v31/public/scale3_agile_matrix.csv) and the paired evidence tables separately. Across three exploratory full-build comparisons the added verification pass recovers two witnessed calls and 19 Joint pairs. No blind inputs were used.

## Study D · Nested dispatch results

[Observed nominations](artifacts/v31/public/SCALE3_AGILE_INNER_RESULTS.md) reached 78 of 85 available pairs with 180 checks. A source-only allocation at the same per-project totals reached 56. Source-only ranking and the native preference at the same widths each reached 68. Three projects contributed the improvement. These are offline outcome joins on real DeepSeek responses. Native graph admission is a separate experiment.

## Study D · Independent panels

The [routing continuation](artifacts/v31/public/SCALE3_AGILE_EXTENSION_PLAN.md) fixes a further 3,770 disjoint groups and 15,891 alternatives. The [nested-scope panel](artifacts/v31/public/SCALE3_AGILE_INNER_PLAN.md) fixes 303 distinct requests and 793 alternatives. Each study has separate project allocation and matched site controls. The programs remain the same nine development projects.

## Study D · Routing results

The [residual routing results](artifacts/v31/public/SCALE3_AGILE_FRONTIER_RESULTS.md) show 24 observed pairs with 81 model nominations, 11 for a static project allocation, 21 for static ranking at the model's chosen sites, and 17 for one static pick everywhere. All 24 model hits match recorded expressions. Four projects favored the model over static allocation, five tied and none favored allocation. These are reviewed nominations on known projects. Verification in the solver and a separate replication are still required.

## Study D · Routing experiment

The [residual dispatch protocol](artifacts/v31/public/SCALE3_AGILE_FRONTIER_PLAN.md) freezes 360 requests and 1,183 options across the nine development projects. It separates choosing useful sites from choosing a target within a site. No result from this development screen changes the original locked comparison or the blind gate.

## Study D · Native pilot

In [three fresh full-mode comparisons](artifacts/v31/public/SCALE3_AGILE_NATIVE_PILOT.md), guided production recall rose from 67.73% to 84.30%, versus 83.08% matched. The guided arm hit 21 more observed pairs than matched and exported 12 fewer total pairs. Both added the same 42 Joint pairs, all from Furl. All 42 match original expressions in two runtime observers. Nine recorded witnesses start at production allocations and eight have all recorded steps in production code. One unobserved Lektor client-only pair was removed in both arms. The pilot cannot authorize blind evaluation.

## Study D · Combined receiver results

The [two-wave comparison](artifacts/v31/public/SCALE3_AGILE_FAMILY_RESULTS.md) records the Celery reversal. Across 103 menus, DeepSeek recovered 12 of 14 opportunities where native first missed, and gave up 13 native-first hits. Among 173 proposals per policy there were 90 distinct witnessed pairs for the model and 89 for native. The difference after removing earlier replay coverage was 55 versus 46, falling to 55 versus 51 when the native ranker could prioritize remaining work. All are opportunities awaiting independent native checks.

## Study D · First family results

The [first paired run](artifacts/v31/public/scale3_agile_family_outcomes.csv) proposed 41 witnessed missing pairs at 73 picks, compared with 34 native and 35 source-only. Only 27 of the 41 had a matching expression. Selection gave 15 witnessed first picks out of 30, including all six sites where native first choice missed a witnessed alternative. These are exploratory proposals with no Joint credit. The [Celery wave](artifacts/v31/public/scale3_agile_familytail.json) uses the unchanged earlier protocol. The [journal through 156 attempts](artifacts/v31/public/scale3_agile_review_2.json) places the cumulative upper estimate at $37.813432602.

## Study D · Ambiguous receiver families

The [receiver-family protocol](artifacts/v31/public/SCALE3_AGILE_FAMILY_PLAN.md) fixes the first 60 development requests across 30 ambiguous sites with 143 candidates, after removing existing C exports and singleton choices. It compares high-reasoning DeepSeek choices against equal-count static controls, mirrors order and separates the enumeration bill. Celery has a separate batch under the same rule. See the [first lock](artifacts/v31/public/scale3_agile_family.json).

## Study D · Native pilot plan

The [native pilot plan](artifacts/v31/public/SCALE3_AGILE_NATIVE_PLAN.md) specifies an experimental publication overlay and a paired name substitution control. The [paused study receipts](artifacts/v31/public/scale3_d_drained.json) cover all 18 starts, including the final five solves. The other 54 stayed suspended. No inference or blind evaluation is authorized by this diagnostic milestone.

## Study D · Paired receiver results

The [96 live responses](artifacts/v31/public/SCALE3_AGILE_ORIGINS_RESULTS.md) produced 47 identical decisions across the 48 reversed menus. DeepSeek selected 22 groups and covered nine missing observed pairs among 26 proposed additions. Taking the static ranker's first choice in those same groups covered the same nine. An exploratory equal-count static score reached eight. No exact expression match was available. These counts measure proposed names only. The cumulative upper cost at this milestone is $37.512034722.

## Study D discovery · Which receiver is worth checking?

The [first pilot protocol](artifacts/v31/public/SCALE3_AGILE_ORIGINS.md) freezes 48 cases with two candidate orders each. A syntax-only screen found 1,150 ambiguous receiver groups. The balanced sample contains 36 from Celery and 12 from Lektor. This probe measures selection and presentation bias. It cannot authorize a blind evaluation. The [commitments](artifacts/v31/public/scale3_agile_origin.json) contain no raw prompt or reply.

## Study D redesign · Measure new calls after verification

The [interim audit](artifacts/v31/public/SCALE3_EDGE_CHECKPOINT.md) traces seven additional C admissions to five statements and two pairs. Every target was already exact at its statement in −V. The nine-project totals stayed at 4,028 observed exports and 3,101 Joint pairs. The earlier D comparison stopped accepting new jobs after 18 starts. Keep its partial results separate. Revised Study D explores additional proof routes on these nine development projects only.

## Study D · Bound the search and count surviving edges

The [preregistered offline test](artifacts/v31/public/SCALE3_STUDY_D_PROTOCOL.md) compares five treatments across 72 project builds. Study C refused all 160 reached, witnessed Scale-3 nominations. Of the 121 missing observed exports at the nine projects' candidate expressions, 104 are expressible by a menu. Dialogue selected 100, cached S3 selected 91 and Bind1 selected 54. These are opportunities. The headline outcome is the net change in distinct observed exports after native verification. Report each lost pair and each surviving two-hop attribution separately. No new inference. The 48 untouched projects remain sealed.

## Study C · Where the selection gains could matter

The [pair audit](artifacts/v31/public/SCALE3_PAIR_OPPORTUNITIES.md) connects 324 trace-supported expression targets to 312 distinct caller–callee pairs across the nine projects. Of 121 such pairs absent from the S2R −V export, 104 were available on a menu. Dialogue identified 100 of those, Bind4 identified 92 and Bind1 identified 54. Dialogue found 2.44 times as many missing observed pairs per submitted name as Bind4. For 90 of those 100 pairs, −V had no candidate at any aligned expression. This analysis measures potential for direct recovery. It does not claim any of these as new solver edges.

## Study C · Reply length and feedback evidence

The [paired trial](artifacts/v31/public/SCALE3_C_DIALOGUE_RESULTS.md) repeated the 101 first-turn length stops under two independent conditions. Allowing 32,768 tokens for reasoning and output yielded 100 normal stops and 99 valid decisions. On the 19 cases with a recorded target in the menu, the first choice matched 18 times with high reasoning and 12 times with direct JSON. There were 66 successful replies over 6,144 tokens. Only the original condition supplied prior suggestions to feedback.

All 627 feedback requests stopped normally and passed the grammar checks. Of the 292 expressions with evidence, First matched 257, Dialogue 275, Bind1 219 and Bind4 269. This measures nomination coverage. The [second 18-cell solver trial](artifacts/v31/public/scale3_s6cr_trial.json) checks the verifier separately. Peak charges for all 1,900 supplementary attempts were USD 5.027785224. Including earlier spending and the uncertainty reserve gives USD 37.355391090 of USD 200. Blind-48 remains sealed.

## Study C · Feedback grammar and completion budgets

The solver input adapter can replace all 1,070 property votes without changing the other 5,717 entries in the combined ballot. These include earlier development inputs. In the [production grammar](artifacts/v31/public/scale3_c_review_syntax.json), ordinary method binding accepts 3,510 of 4,590 menu entries. A further 166 have an unknown descriptor or unpacking effect. The other 914 fail with too many positional arguments (345), missing required arguments (424), multiple values (1) or unexpected keywords (144). These are applicability checks. They establish no data flow. The [output-limit amendment](artifacts/v31/public/SCALE3_OUTPUT_LIMIT_AMENDMENT.md) fixes the new 32,768-token allowance and pairs two recovery strategies on first-round truncations. The first round and the cached solver study keep their original results.

## Study C · Live inference registration

The signed [supplement](artifacts/v31/public/SCALE3_LIVE_EXTENSION.md) fixes all 1,070 production property questions, including the earlier abstentions. A new 18-cell arm will use the same verifier as the offline comparison. The [request commitments](artifacts/v31/public/scale3_c_live_plan.json) have 635 sites with static diagnostics. Median and maximum input sizes are 4,842 and 15,737 bytes. Method menus contain 1 to 28 entries. Budgeted at maximum reservations, the panel would require USD 10.923874. The inclusive [USD 200 limit](artifacts/v31/public/scale3_cumulative_ceiling.json) includes past spending and a USD 30 uncertainty reserve. The [feedback comparison](artifacts/v31/public/SCALE3_DIALOGUE.md) prespecifies one additional turn for 627 ambiguous menus. It preserves the other 443 predictions. The separate transport check used 71 input and 74 completion tokens with a peak charge of USD 0.000110100.

In the original [Scale-3 diagnostic](artifacts/v31/public/scale3_demand_headroom.csv), 84 witnessed nominees were missing from the −V export. The verifier refused 48. The other 36 never reached a proof attempt. Blind-48 remains sealed.

## Study C · First-turn evidence

The [first live property round](artifacts/v31/public/SCALE3_C_LIVE_FIRST.md) completed 1,070 questions and an isolated, separately charged smoke check. On 292 production expressions with recorded targets, an earlier S3 set matched 268, Bind1 matched 219, Bind4 matched 269 and the new First policy matched 257. All 101 length stops used the full allowance for reasoning and returned no answer text. Peak charges for this round were USD 2.370198204. Previous charges and reserves leave USD 165.302195930 under the single USD 200 cap at this point.

The [feedback plan](artifacts/v31/public/scale3_c_review_plan.json) fixes 101 matched pairs of transport tests and 627 revisions. The [registration of the 18 direct solver comparisons](artifacts/v31/public/scale3_s6cl_trial.json) keeps the cached study unchanged. The treatment never selects between first-round responses and diagnostic answers on the basis of their outcomes. The proposal census and the proof audit use separate denominators.

## S6A · First repair results

The [first repair](artifacts/v31/public/SCALE3_PROJECTION_REPORT.md) repeated 66 solves on the fixed inputs. In guided full production, closed predictions 3,204 → 3,084, observed exclusions 15 → 0 and joint exact hits 3,110 → 3,110. In L, closed-type errors per closed coordinate were 0/3,084 real and 0/3,084 raw for production, 0/10,926 real and 0/10,926 raw for all files and 0/3,054 real and 0/3,054 raw for the independent library build. See the [flag-by-flag audit](artifacts/v31/public/SCALE3_TYPE_FORENSICS.md). The [incident table](artifacts/v31/public/scale3_s6a_type_incidents.csv) and [module breakdown](artifacts/v31/public/scale3_s6a_module_coverage.csv) distinguish regained coverage from withdrawn claims. All 48 unseen repositories remain sealed.

## Study C · Prospective verification lock

The [final offline protocol](artifacts/v31/public/SCALE3_STUDY_C_PROTOCOL.md) binds 108 cells to the [cumulative source patch](artifacts/v31/public/scale3_s6c.patch). The [supplementary B control](artifacts/v31/public/SCALE3_SCAN_EXTENSION.md) accounts for all twelve Dev-6 Scan builds separately. The [baseline coordinate audit](artifacts/v31/public/scale3_s2r_flag_details.csv) and [test patch evidence](artifacts/v31/public/scale3_type_provenance.json) distinguish real observations from test interventions. No additional model calls are authorized by these experiments.

## Scale-3 · S6 repair studies

The [two source locks and QA history](artifacts/v31/public/SCALE3_REPAIR_LOCK.md) preserve the registered solver and publish the two experimental patches separately. They cover 66 projection treatments and 286 cumulative treatments. The 48 blind projects remain untouched.

## Scale-3 · S5 complete comparison

The [registered result](artifacts/v31/public/SCALE3_PRIMARY_REPORT.md) covers 286 solves and 431 evaluation views. On the nine development projects, L recovered 187 more observed production pairs than P0 and exported 33 fewer pairs. P0 and L both had 15 observed type violations. The 48 remaining projects stay blind. Read [the safety audit](artifacts/v31/public/SCALE3_SAFETY.md), [the 18 inspected cases](artifacts/v31/public/SCALE3_CASES.md) and [the follow-up design](artifacts/v31/public/SCALE3_FOLLOWUP_PROTOCOL.md).

## Scale-3 · S4b worklist accounting

The [measurement amendment](artifacts/v31/public/SCALE3_WORKLIST.md) separates the native limit of 250 producer groups from the selected K = 512 prefix and the CPU deadline. The solver and all registered comparisons remain unchanged.

## Scale-3 · S4a protected comparisons

The [paired analysis](artifacts/v31/public/SCALE3_PAIRED_ANCHORS.md) covers all 36 P0 and L anchors. Guided analysis recovered **4,029 of 6,716** observed production pairs, up 187 with 33 fewer exports. Joint hits increased by ten on Dev-6 and stayed level on Scale-3. Both treatments missed the same observed types at 15 production coordinates. The 48 other projects remain blind.

## Scale-3 · S3 inference

The [inference report](artifacts/v31/public/SCALE3_INFERENCE.md) reconciles **5,967 DeepSeek Flash requests** with the S2R lock and the private journal. The provider recorded 78.68% cached input tokens. The estimated charge for these operations is USD 0.698936910. The [active matrix](artifacts/v31/public/scale3_matrix_plan.json) still determines which proposals improve the solver.

## Scale-3 · S2R restart

The [amended preflight](artifacts/v31/public/SCALE3_S2R_PREFLIGHT.md) covers **286 solves, 5,967 initial DeepSeek Flash operations and nine development inputs**. The branch uses one corrected solver. The [input alignment audit](artifacts/v31/public/SCALE3_ALIGNMENT.md) verifies that all 3,937 full-build seed offers retain the frozen production candidates and weights. Nested-dead controls recover 4 of 4 in ordinary and library evaluations. [Earlier pilot activity](artifacts/v31/public/scale3_retired.json) is segregated and billed. All 48 blind projects remain reserved.

## Scale-3 · Solver and reference checkpoint

[Engineering checks](artifacts/v31/public/SCALE3_ENGINE.md) and [the dual-observer census](artifacts/v31/public/SCALE3_CENSUS.md) cover three pinned repositories with 140,154 input lines. The two CPython observers agreed on 5,112 passing tests. The production reference has 5,301 caller–callee pairs, 5,105 call-expression witnesses and 17,714 type coordinates. The [registration](artifacts/v31/public/SCALE3_REGISTRATION.md) reserves the other 48 projects.

## Milestone 85 · Which exact pairs depend on the nomination?

The [finite-method study](artifacts/v31/public/FINITE_METHOD_REPORT.md) compares 2,992 fresh analyses of 160 programs. Directed P0 reaches 330 joint hits, L reaches 331 and exhaustive static enumeration reaches 334. The model supplies one useful direction at a call already present in the exact client graph. Neither protected policy loses a reference pair or adds an extra. [DynMicro has passed and is frozen](artifacts/v31/public/DYNMICRO_ACCEPTANCE.md) at 96.208% native, 99.110% events and 99.801% body F1 using the prospective decoder.

## Milestone 84 · Per-application decorator returns

The [matched experiment](artifacts/v31/public/DECORATOR_RETURN_REPORT.md) keeps all five additional joint Furl library hits and removes 15 unwitnessed exports per arm. Five-hop unsupported counts fall by 99 for P0 and 100 for L. The 1,496 paired micro solves show no pair changes. One program changes its state digest.

## Milestone 83 · Entry-specific native statement storage

The [entry study](artifacts/v31/public/INVOCATION_STORAGE_REPORT.md) adds evidence for 20 of 32 L misses in a separate invocation view. It leaves the ordinary whole-graph gate unchanged.

## Milestone 82 · Native external callers in separate library analyses

The [paired library preflight](artifacts/v31/public/NATIVE_LIBRARY_REPORT.md) removes eight false negatives and four closed-type violations per policy on the first four projects. Both keep 439 observed coordinates closed. Zero retained negatives leaves negative coverage unproven.

## Milestone 81 · Preserve speculative provenance for rebound global functions

[M81 admission comparison](artifacts/v31/public/DECORATED_SEED_REPORT.md) examines all 1,496 paired receipts. Seven variants of one program change their admitted atom. The original static arm recovers one observed speculative call. The original model selection is unchanged.

## Milestone 80 · Keep the original function at the decorator application

[M80 transfer report](artifacts/v31/public/DECORATOR_STAGE_REPORT.md) traces 36 conflicting first stages across two full projects. Repairing the operand recovers five observed exact pairs in Furl for each policy, at the cost of 15 unmatched pairs. The 1,496 DynMicro receipts show one additional joint hit, unchanged exported F1 and no protected violations.

## Milestone 79 · Verify and withdraw calls through property receivers

[Property controls](artifacts/v31/public/PROPERTY_PROBE_REPORT.md) test 16 ordinary solver outputs. Eight positive runs export the method and withdraw it on invalidation. Four wrong requests and four disabled controls add no such call. Directed and exhaustive checks agree.

## Milestone 78 · Measure policy disagreement and locate missing receivers

[M78 · pre-seed evidence and the first package check](artifacts/v31/public/NOMINATION_REPORT.md) compares all 630 production offers per mode. Among 110 changed nonempty choices, only 17 have a located base instance. The first full Furl run retains open ports on 161 proved class reads. Attribution awaits the paired controls.

## Milestone 77 · Native calls, exact evidence and body entry on DynMicro-160

[Read the paired study](artifacts/v31/public/BODY_OBSERVER_REPORT.md). Across 2,992 solver receipts both protected policies recover 472 of 504 ordinary pairs, 459 exact hits and 325 exact hits shared by native and exported records at the same line. DeepSeek removes five unmatched pairs and ties on hits. Its native F1 is 95.161%, with zero observed safety failures and 64 of 166 decoys retained. The separate body observer reaches 99.301%. That diagnostic leaves the 99% primary gate open.

## Milestone 76 · Recover native calls from a consumed generator and literal methodcaller

The [twelve-run intervention](artifacts/v31/public/GENERATOR_EVIDENCE.md) separates two effects. Consuming a starred generator recovers two methods in the current graph. Adding the literal methodcaller rule records both at statement 66 in the native store. U, P0 and L all move from one to three joint hits out of four. The result is shared. The remaining source caller differs from the profiler's active ancestor. The two new transfers are opt-in and the common frontend extension is reported separately.

## Milestone 75 · Recovering Furl calls with speculative lexical support

The [spare-capacity trial](artifacts/v31/public/LEXICAL_OFFER_REPORT.md) restores Furl's set-to-helper call at line 45 in both corrected policies. Eleven additional proposals each recover five P0 and two L graph hits. No direct losses or new unwitnessed direct pairs appear. Five-hop unwitnessed destinations rise by 19 and 13. WTForms has no applicable offers. All exact native and current line sets stay unchanged. The optional rule remains outside the original study.

## Milestone 74 · The six main policy comparisons on Dev-6

[Read the 72-run report](artifacts/v31/public/DEV_PRIMARY_REPORT.md) and [download the project table](artifacts/v31/public/dev_primary.csv). On full input L recovers 978 of 1,412 observed production pairs against 948 for P0, with 64 fewer exports. At five hops it reaches 85 additional destinations through witnessed edges and removes 1,149 unwitnessed destinations. All 24 pre-collapse comparisons match.

The archived model requests produce zero new proof-owned writes. The [M73 audit](artifacts/v31/public/RECEIVER_AUDIT.md) invalidates attribution of the apparent native gain. Neither protected policy makes an observed full-source type, exit or negative error in the classified universe. Both withdraw every negative and misclassify eight executed functions on library-only inputs. This comparison uses the original engine. Corrected runs must stay separate. The transfer gate is closed.

## Milestone 73 · Require an independent producer before treating a receiver as exact

[Detailed audit](artifacts/v31/public/RECEIVER_AUDIT.md) · [Pair counts](artifacts/v31/public/receiver_comparison.json) · [Controlled interventions](artifacts/v31/public/receiver_provenance.json)

The original Dev-6 production run with test callers recovers 978 of 1,412 observed pairs in L versus 948 in P0. Exports fall from 2,955 to 2,891. Of two extra exact exports, only one has matching native support. A library-only counterfactual found a declaration-based receiver fallback on four apparent gains. Removing that contribution left all four calls speculative.

The global correction on Furl and WTForms retains a 280 to 268 library hit advantage, with both policies at 142 exact export hits and 103 with matching native lines. These two diagnostic retests use the original policy decisions. The other arms remain separate. The 57-project gate stays closed. Run `python -m scripts.v31.fp_receiver_summary` and `python -m scripts.v31.fp_project_contrasts` to check the numbers.

## Milestone 72 · Verify callable instances at native call sites and compare exhaustive matching

[Study and losses](artifacts/v31/public/CALLABLE_EVIDENCE.md) · [Plan](artifacts/v31/public/CALLABLE_EXPERIMENT_PLAN.md) · [Statement evidence](artifacts/v31/public/callable_evidence.json)

The new opt-in rule checks the allocation and callable binding at the actual use. It preserves open ports. On WTForms, 58 requested L statements have native and current-client backing across 46 distinct caller–callee pairs. The requested P0 arm obtains 57 statements. Exhaustive P0 matches the 58th, a production validator call. The requested L arm gains 30 all-files hits but loses three production hits against its own original run. No exclusive model benefit follows from this control. Run `python -m scripts.v31.fp_invocation_witness` for the offline evidence check.

## Milestone 71 · Measure DeepSeek selection at 630 original expression spans

[Selector report](artifacts/v31/public/COUPLED_SELECTOR_REPORT.md) · [Expression records](artifacts/v31/public/coupled_choices.json) · [Counts](artifacts/v31/public/coupled_choices.csv)

The two observers agree on 419 site–target pairs at 337 expressions. At least one target appears in the original menu at 317. P0 selects a match at 229, compared with 282 for the model’s first answer and 288 for its whole set. The 70 gains and 11 losses include two off-menu Furl recoveries. DiskCache and Furl account for 53 of the 59 net gains. These are input-policy results. The separate coupled matrix tests which choices produce published edges and independent exact support.

The clean M70 publication passed 4,964 tests with two external-fixture skips. Run `python -m scripts.v31.fp_dev_menu` for the offline choice replay.

## Milestone 70 · Complete the 1,440 paired micro sessions

[Full report](artifacts/v31/public/COUPLED_MICRO_REPORT.md) · [Native through event views](artifacts/v31/public/coupled_micro_views.csv) · [Safety](artifacts/v31/public/coupled_micro_safety.csv) · [Pair changes](artifacts/v31/public/coupled_micro_changes.csv)

P0 and L tie on 470 of 504 native hits and 457 exact-supported hits. L removes five false positives. Its native F1 gain of 0.476 points has a paired 95% interval of −0.328 to +1.396. L scores 98.50449% with the shared entry and event clients. A post hoc decoder sensitivity reaches 99.00794% in that view with no increase in exact support. The primary 99% target remains open.

No type, exit or reachability failure is observed for either protected treatment. Both collapsed controls lose three observed types. They silence eight and seven executed functions respectively. These results concern measured functions and sites. All 320 pairs pass admission equality. The report gives offline checks, per-case losses and decoder replay.

## Milestone 69 · Freeze the nine coupled arms and the micro panel

[Execution protocol](artifacts/v31/public/COUPLED_EXECUTION.md) · [Micro request hashes](artifacts/v31/public/micro_requests.json) · [Normalized decisions](artifacts/v31/public/micro_decisions.json) · [Cost receipts](artifacts/v31/public/api_accounting.csv)

The two panels now contain 1,153 successful initial responses with zero truncations. The model received 333 new micro requests and used 557,487 input tokens, 401,664 cached tokens and 6,582 output tokens. Their estimated cost is $0.057055284. The entire coupled request schedule cost an estimated $0.267879648, with 75.35% input cache reuse. The conservative cumulative ledger stands at $30.665835066 including the unknown-history reserve.

The micro solver will consume 64 of 99 nonlocal proposals for verification and 57 of 74 source selections as compatible offers, including 16 reflective singletons. Fourteen replies copied a signature instead of naming a symbol. We retain all strict rejections. These counts describe the solver inputs. They give no evidence of recall or precision gains.

`python -m scripts.v31.fp_micro_plan` verifies the public decision index offline. Use `python -m scripts.v31.fp_matrix L 15 full` for a staged Dev-6 run, or `python -m scripts.v31.fp_micro B micro` followed by each other arm in its own interpreter on the isolated cases. The paired checker verifies identical inputs and admissions before scoring. Use the experimental collapsed controls only in a dedicated process.

## Milestone 68 · Separate guarded fallback proofs from supported calls

[Caller-guard receipts](artifacts/v31/public/caller_guards.json) distinguish a successful source check from the stronger obligation to prove a normal return at a particular call. All eight DiskCache hypotheses were examined. Four deque methods need two omitted flags, three scalar callers check identity, and one caller can pass a different fallback. These findings alone confer no return type.

The coupled native path can discharge an immutable local sentinel, a unique producer call and a single ordinary allocation on the non-fallback path. In two paired examples the tuple case added a native and exported exact call to `Box.act`. The scalar case already had that call. Both relationships were revocable, with local refinement on or off. Recheck using `python -m scripts.v31.fp_guard_audit` in the test environment.

## Milestone 67 · Seal the coupled DeepSeek panel

[Normalized replies](artifacts/v31/public/fixpoint_decisions.json) now cover all 820 [initial requests](artifacts/v31/public/fixpoint_requests.json). All completed without truncation. DeepSeek named compatible sets for 480/630 sites, declined 104 and failed schema or compatibility checks on 46. The 516 surviving names still require native admission. It offered 61/134 nonlocal hypotheses plus eight caller guards. No extra lookup was requested. The model retained 189 of 384 scheduling votes. No graph or safety outcome follows from these counts.

Run `python -m scripts.v31.fp_decisions` offline. The [cost journal](artifacts/api_cost_ledger.csv) includes the earlier calibration calls. The coupled batch used 2,531,861 input tokens with 1,926,144 cached and 14,627 output tokens at an estimated $0.210824364. The cumulative upper charge including the $30 prior reserve is $30.608779782 of $50.

## Milestone 66 · Verify production symbol coverage before resuming the fixed panel

[WTForms inventory](artifacts/v31/public/index_coverage.json) · [M61 request schedule](artifacts/v31/public/fixpoint_requests.json).

The production input has 21 modules, 92 classes, 218 functions or methods and 595 call expressions. Inside the package, independent AST enumeration and the index agree on 89 classes and 216 functions or methods. All 210 method queries round-trip through the public lookup API, including all 26 widget classes with a callable implementation and both named `validate_*` methods. Discovery now reaches 32 `Field` descendants, up from 30. It handles a nested imported base and a package re-export. Initial requests and ranks are unchanged.

## Milestone 65 · Carry certified receiver facts through native dispatch to the client

[Certificate-to-edge evidence](artifacts/v31/public/certified_dispatch.json) · [Reproduction](scripts/v31/fp_dispatch_audit.py) · [Integration tests](tests/soundness/test_verified_dispatch.py).

All 14 M57 receiver proofs already had exact incoming support at 27 distinct call coordinates in both native and exported storage. None of the 44 retained structural hypotheses led to a new stored contract write. The 759 plateau cannot be resolved by relabeling these facts.

A separate gap involved calling a verified object directly. The client could infer `__call__` while the native graph omitted it and lost the return flow. The verifier now links the actual consumer to its certificate. With local refinement on and off, the 15 small programs produced a total of 20 distinct certificate-linked calls, 13 newly exact native edges and four newly exact client edges per setting. Three native and six client alternatives were removed per setting. All newly added native support retracted. These are targeted controls. The coupled benchmark claim remains untested.

## Milestone 64 · Retain class-body bindings and propagate conditional protocol receivers

[Furl replay and scope evidence](artifacts/v31/public/wrapper_replay.json) · [Regression tests](tests/soundness/test_descriptor_aliases.py).

An ordinary method copy keeps the original code owner and gains an open callable record under the alias. The pinned Furl source instead defines an inherited `__str__` twice under a version guard. Both implementations now pass the actual speculative receiver into `__unicode__`. Its `self` changes from absent to open with the witnessed class. Neither class identity nor a string is invented as the first argument. The global Furl pilot reaches 186/268 witnessed production pairs with the allocation fix, including 146 exact hits. The 65 closed production coordinates are unchanged.

## Milestone 63 · Trace and recover four Furl hits without changing frame quarantine

[Thirteen Furl controls and six project replays](artifacts/v31/public/fallback_interventions.json) · [Common allocation rule](artifacts/v31/public/FIXPOINT_COMPARISON_PLAN.md).

The historical 386 → 382 accept drop came entirely from Furl. Holding the 198 eligible earlier requests fixed produced 163 production hits in both shared and split modes. Holding the later 200 fixed produced 159 in each. Removing four constructor requests reproduced the loss. Restoring just lines 942 and 950 recovered all four downstream pairs through three speculative calls to `remove`. Neither the dormant-frame guard nor the mixed-frame policy changed.

A general admission-aware fallback now skips bare methods that require a receiver receipt. The archived global pilot gained 25 production hits, 25 unmatched predictions and no exact-supported hits. All six retain zero verified type and exit discrepancies. This is a development control with archived choices. The fully coupled model comparison is separate.

## Milestone 62 · Resolve two test-local classes with paired file evidence

[Two observer receipts](artifacts/v31/public/lexical_witness.json) · [Calibrated gate](artifacts/v31/public/FIXPOINT_COMPARISON_PLAN.md) · [M60 statistical report](artifacts/v31/public/PYXIS_V3_1_FIXPOINT_PROGRESS_M60.md).

A rerun of both Furl observers preserves the full projected event digests. The same 2,820 closed coordinates now have zero residual mismatches across all files. The 41 raw flags remain visible. Production stays at 716 closures with zero verified mismatches. Neither population has an observed dead exit. The 47 escaped parameters can stay open. Run `python -m scripts.v31.fp_file_evidence` to verify the evidence against the public M60 totals.

## Milestone 61 · Lock the integrated comparison and retain the calibration calls

[Design and promotion criteria](artifacts/v31/public/FIXPOINT_COMPARISON_PLAN.md) · [Initial request schedule](artifacts/v31/public/fixpoint_requests.json) · [M60 statistical report](artifacts/v31/public/PYXIS_V3_1_FIXPOINT_PROGRESS_M60.md).

The panel contains 630 source sites, 48 role batches, 134 nonlocal checks and eight caller-aware sentinel requests. Four PyJWT calibration calls are already included. The provider returned four complete JSON objects using 14,087 input and 158 output tokens. Cache reuse was 51.79% overall and 71.71% after the first request. The cost estimate was $0.002270676. The benchmark-level model comparison is pending.

## Milestone 60 · Report native solver gains and the exact coordinates still open

[Read the statistical report](artifacts/v31/public/PYXIS_V3_1_FIXPOINT_PROGRESS_M60.md) · [Download the aggregate measurements](artifacts/v31/public/fixpoint_m60.json).

On exactly 1,412 observed production pairs, replaying the earlier model choices gives 878 hits and 759 exact-supported hits in the global pilot, compared with 774 and 628 before the solver changes. Five-hop unwitnessed counts fall from 4,559 to 3,648. The matched M50 static and model selectors tie at 759 exact hits. The M57 pilot loses four Furl hits against M50. These are engineering results. The paired live treatments remain pending.

Across 5,698 observed production coordinates there are zero residual closed-type flags and zero dead exits. The separate all-files audit retains two Furl lexical class discrepancies. Ten of the 60 original production losses close again. Promotion is held.

## Milestone 59 · Seal 630 source-only review sites and a shared advisory protocol

[The new directory](artifacts/v31/public/fixpoint_directory.json) fixes all six source hashes, top-20 lists, overflow names and static tie decisions before any new inference. The menu contains a production option at 625 sites. Five sites have only fixture symbols. Another 41 have fixture names outside a production menu. We disclose these separately. No test body, trace, witness or test default is passed to the provider. A lookup can propose a compatible symbol by name or opaque ID, and each selection still needs independent source and IR admission.

To verify using the pinned masked trees, run `python -m scripts.v31.fp_directory check`. The six tables also reproduced from the original finite base graphs. Compact advisory tasks share the same initial instruction and project data. Both budget ceilings apply to the durable journal. This checkpoint uses zero additional inference calls.

## Milestone 58 · Add an isolated single-layer control with exact proposal matching

The evaluation harness records each admission attempt and accepted atom, including its receiver and lexical anchor. Both runs use the same solver through admission. Only the experimental control rebuilds every slot under a union of exact and heuristic atoms, discards open ports and routes into one frame. Subsequent worklist joins use that same domain. This control is intentionally unsafe. It is unavailable through the production options.

The paired regression tests assert identical proposals and accepted supports, an actual change in solver storage, a fresh rederivation on abstention, and the same protected behavior before and after the control. A changed group fails pairing. Run `python -m pytest -q tests/soundness/test_experimental_domain.py`.

## Milestone 57 · Prove receiver types separately from whole-project caller closure

The type client can now certify the first parameter of a directly bound, non-escaping method without turning an unrelated opaque call into a closed call. It requires exact, non-heuristic receiver atoms, matching site coverage, a unique ordinary declaration and immediate uses. Where another callee remains possible, the unbound signature must be impossible. The rule leaves ordinary arguments, call targets and negative reachability unchanged.

A test with a default parameter caught an important distinction. The binder uses the definition-time temporary when resolving defaults. The rule now requires a definite Python binding error to rule out unbound invocation. The focused snapshot passed 655 checks, including all 17 cases in `tests/soundness/test_formal_closure.py`.

## Milestone 56 · Close project-class alternatives and propagate checked normal guards

The checker starts with proposed class sets and removes alternatives whose return sites lack native constructor evidence or depend on a rejected summary. A recursive component needs a concrete root. The verifier then checks call shape and identity before writing to a caller's normal result. A second pass can use that result to verify a failure-exit guard, a one-hop predicate helper, or an identity check with a caller-supplied singleton sentinel.

In a two-class factory test, both implementation types survived at the factory. A validator that raises on the second type retained only the first on normal completion. The worklist required at least two certificate batches. Removing the factory proof also removed the dependent narrowing. See `tests/soundness/test_class_sets.py` and `tests/soundness/test_normal_return.py`.

## Milestone 55 · Check fresh initialization, explicit registration and strong reads

A builder role now schedules a recency proof in addition to one-object context selection. The checker follows a fresh receiver through direct field writes and straight-line helper calls. It can prove a field or literal-key lookup in a later method. The consumer result gets its own retractable write. The shared heap keeps its full may-set.

In the two-object regression, the first object was initialized with 13, overwritten with 17 and read before escape. The second was initialized with 23. Only the two individual reads closed to 17 and 23. In another test the initializer inserted one implementation and a register method inserted a second. The consumer's key selected only the second implementation. Run `python -m pytest -q tests/soundness/test_recent_objects.py` for all 24 cases.

## Milestone 54 · Prove bounded reflective dispatch and preserve independent positive support

An unknown argument and a guessed target need different treatment. An independently supported entry with an open operand can still support a literal or a known global in the body. Both use the speculative return frame. A callback that arrived only as a heuristic stays heuristic even when an independently known entry shares that frame.

For a canonical `getattr`, the checker resolves ordinary declarations along a single unambiguous inheritance chain. It recomputes the full requested set. A formatted suffix leaves an open residual. Only a complete, isolated, literal normal lookup may narrow. In the literal regression the checked call gained one exact method and its return became a closed integer. Withdrawing the proof removed that edge.

## Milestone 53 · Write certified normal results back into the native fixpoint

Stage 1 now checks structural return shapes with joint Houdini, reconstructs the write set of a fresh map, and checks tuple positions from all certified alternatives. The trusted pass runs after native settlement, runs the worklist again for accepted writes, then checks for further proofs. Seed injection is followed by another check. Certificate ownership and input dependencies survive into the local refinement session.

In the paired test, ordinary flow through a fresh dictionary let `build()['A'].act()` reach both classes and left the result open. The proof selected one method and closed the result to 13. The second position of a two-element tuple independently produced 14. Withdrawing the map certificate restored the original two destinations and an open result. Both local settings pass. Run `python -m pytest -q tests/soundness/test_verified_writeback.py`.

## Milestone 52 · Recover repository symbols outside the menu and respect explicit abstention

A menu is a prompt budget. The selector accepts repository IDs beyond rank 20, supports paged read-only searches for subclasses, writers and MRO prefixes, and can reserve a site for an explicit `NO_VALID_TARGET`. A nonempty group has at most three distinct targets. A group must contain a base declaration that every other selection overrides. The trusted gate reconstructs the declarations, signature, live source site and ownership before any conditional injection.

The off-menu fixture has more than forty concrete overrides. The second results page has fourteen entries and the last out-of-menu choice works by both qualified name and ID. Group sizes 1, 2 and 3 produce exactly that many heuristic edges with an open port. The abstention fixture produces zero even with fallback enabled. These are reproducible mechanism checks in `tests/soundness/test_open_seed_sets.py`.

## Milestone 51 · Quarantine conditional arguments and returns on the native worklist

Pass `PointerAnalysisOptions(fixpoint=FixpointPlan())` to opt in. The worklist maintains two local frames for eligible functions, joins only active versions for public queries, and reads the caller's own result at a call site. Source-level effects and caller-closure checks remain conservative. A native open-member proposal propagates a bound representative and heuristic arguments. It cannot close a receiver or turn a conditional edge into an exact one.

The paired three-call regression reproduced a string flowing into an independent integer result without splitting. With splitting, the integer was unchanged and the conditional string disappeared after certificate invalidation. The library-entry test distinguishes an independently constructed instance from the additional conditional class representative. Run `python -m pytest -q tests/soundness`. These are mechanism checks. The six-project effect is measured separately.

## Milestone 50 · Bind descriptor and protocol arguments before propagating results

The fixpoint charter’s native correction uses the declaration, the decorator application and the receiver. A callable property produces separate getter and invocation edges. Static methods consume the original operands. Class methods receive the runtime class, including a derived class. Implicit containment, subscripting, missing-name access, string conversion and iteration bind their protocol arguments independently. Class-body aliases preserve the original function. Inherited protocol hooks on open allocations remain conditional.

The symbol gate also checks raw method proposals. In a diagnostic run the previous fallback passed strings from an unrelated mapping operation into a method’s receiver slot. A bare method symbol can no longer authorize that binding. [Native tests](tests/soundness/test_descriptor_protocols.py) inspect atoms, arguments and call edges. [Identity tests](tests/soundness/test_runtime_identity.py) require live metaclass ancestry or a verified module binding. The legacy suffix check appears only as an audit comparator.

Run `bash scripts/v31/check_runtime_types.sh --identity-all /absolute/new/path` to capture both CPython 3.12 observers in disconnected processes after downloading the pinned public inputs. [The solver](scripts/v31/fp_native.py) and [the observer audit](scripts/v31/fp_inclusion.py) run in separate processes. The production promotion decision requires the completed matched matrix.

## Milestone 49 · Replace the analyzer freeze with executable provenance checks

The fixpoint charter calls this first stage M42. Existing milestones 42–48 stay in history. This checkpoint covers governance only. The twelve analyzer sources are editable. The eleven golden probes retain their original byte digests. Both monoliths retain only the three size and complexity exemptions. The layer, network, benchmark and heuristic-promotion checks still run.

[Five executable laws](tests/soundness/test_algebraic_provenance_laws.py) run in pytest and public replay. They cover all 32 small product states, 1,024 ordered pairs, 32,768 associativity triples, both join paths, delta reconstruction, open-port persistence and separate widening of 256 constants. These finite checks supplement behavioral and runtime testing. They cannot establish global soundness. No model requests were made for this change.

## Milestone 48 · How much value remains after breaking static ties by inheritance?

A source-only control counted unambiguous inheritance paths for tied first-rank methods. It changed 22 of 366 choices and reproduced the model's dispatch choices on all 17 Arrow description sites. On 236 ambiguous inputs the first rank, inheritance rule and DeepSeek produced 46, 54 and 114 exact-expression matches. Excluding Arrow gives 45, 45 and 105. The rule was designed after inspecting Arrow.

In the full-tree global solver the corresponding production hits were **756, 760 and 774** among 1,412 observations. All three had 628 exact-supported hits. Relative to the inheritance rule the model left 27 fewer unwitnessed direct exports, 58 more supported five-hop destinations and 152 more unsupported five-hop destinations. The +14 direct hit difference comes from three of six projects. Its descriptive signed-rank p-value is 0.25, 1.0 after Holm adjustment across 20 contrasts.

[Changed selections](artifacts/v31/public/inheritance_changed.csv) · [Subsets](artifacts/v31/public/inheritance_panel.csv) · [Direct](artifacts/v31/public/inheritance_direct.csv) · [Reachability](artifacts/v31/public/inheritance_indirect.csv) · [Type audit](artifacts/v31/public/inheritance_audits.csv) · [Design](artifacts/v31/public/inheritance_plan.md). Optional source rerun in a fresh checkout with `bash scripts/v31/rebuild_inheritance.sh`.

## Milestone 47 · What finishing the selected solver queue actually recovers

In the earlier solver the DeepSeek source proposals contained 82 observed production pairs. The 60-second queue recovered 18 of those pairs. At 300 seconds it recovered 22 and the completed queue recovered 24. Both late additions occurred on Arrow and also appeared in H and A. **58 of 82 pairs still lacked an export** with no work deferred. The remaining deficit cannot be attributed to an unfinished local queue. Other limits and binding choices still apply.

[Per-project contrasts](artifacts/v31/public/queue_completion.csv) · [All source-pair paths](artifacts/v31/public/queue_completion_paths.csv) · [Run and audit counts](artifacts/v31/public/queue_completion_runs.csv) · [Protocol](artifacts/v31/public/queue_completion.md). This diagnostic uses the earlier solver and retains both known raw inclusion defects.

## Milestone 46 · Which locale implementations can an Arrow call reach?

A [directed workload](artifacts/v31/public/locale_plan.md) exercised 17 sites in `Arrow.humanize` in both time directions. Each observer checked 6,392 calls. Across 80 equally weighted receiver classes DeepSeek matched 2,494 of 2,720 direct entries (91.69%), against 34 (1.25%) for first rank. Under the English default it matched only **2 of 34**. Every one of the 98 site and candidate combinations had a normal return somewhere on the grid. The eleven Arrow choices lacking suite corroboration were therefore feasible on other inputs.

See the [summary](artifacts/v31/public/locale_summary.csv) and [per-expression results](artifacts/v31/public/locale_dispatch.csv). Use `bash scripts/v31/check_runtime_types.sh --locales NEW_DIRECTORY` to run the separate finite grid again. No entry from this post hoc study is added to the primary score.

## Milestone 45 · Direct runtime checks at all 366 scheduled call expressions

Both observers mapped all 366 expression spans. In the 236 ambiguous menus the model selected 195 times, with **114 exact-expression matches** against 46 for static rank one. There were 69 gains and one loss. Of 107 archived model pair matches, 94 were confirmed at their expression. New DiskCache observations supplied another 20 matches. The archived and fresh evidence remain separate.

[Scores by project](artifacts/v31/public/position_scores.csv) · [Paired effects](artifacts/v31/public/position_comparisons.csv) · [Test outcomes](artifacts/v31/public/position_outcomes.csv) · [Protocol](artifacts/v31/public/position_plan.md). To collect again use `bash scripts/v31/check_runtime_types.sh --positions NEW_DIRECTORY`.

## Milestone 44 · Class identity at every Mezzanine discrepancy

Two new test processes reproduced all original lexical type observations and outcomes. At each of the ten flagged sites the value was a class object and the original, unerased `builtins.type[...]` prediction named that class in all nine treatments. Four classes matched their current module bindings by identity. For six local definitions only their outer class-object status and qualified names could be checked. [Results](artifacts/v31/public/class_identity.csv) preserve all 180 original flags over both phase scopes and all treatments. These findings do not certify unobserved executions.

See the [identity protocol](artifacts/v31/public/identity_plan.md). The offline replay checks each retained record against the M43 coordinates. Use `bash scripts/v31/check_runtime_types.sh --identity NEW_DIRECTORY` for a new, isolated observation.

## Milestone 43 · Two independent observations of runtime types across Dev-6

The [supplemental audit](artifacts/v31/public/runtime_witness.csv) uses profiles and interpreter monitoring on the same six pinned projects. Each observer recorded 2,828 passing, four failing and eight skipped tests. Only passing call phases enter the headline intersection. There are **22 distinct flagged coordinates** across nine treatments. H, static S2 and model O2 have the same 18. The guarded S2 and O2 have the same ten, all also flagged in B. No observed normal return was declared dead among 2,742 checked exits per treatment.

See the [site table](artifacts/v31/public/runtime_witness_sites.csv), [suite outcomes](artifacts/v31/public/runtime_witness_observers.csv) and [protocol](artifacts/v31/public/type_plan.md). Each arm column in the site table includes the state, predictions and missed observations. An empty missed list at a missing or open control is **not** evidence of closed coverage. The offline replay checks these records without network access. For a separate collection use `bash scripts/v31/check_runtime_types.sh NEW_DIRECTORY` on Linux with CPython 3.12, bubblewrap and public source and wheel access. The runner reports differences from the saved captures.

## Milestone 42 · Six-project statistical progress report

Read the [detailed Markdown report](artifacts/v31/public/PYXIS_V3_1_PROGRESS_2026_12_31.md) for results through M41, the 04:09 UTC replication checkpoint and the 04:16 UTC class identity follow-up. It contains 26 tables, project-level comparisons, uncertainty, budget accounting and the next experiments. The supplemental traces are provisional and the five promotion requirements remain open.

## Milestone 41 · Check one repair round and audit repeated DeepSeek inputs

**DeepSeek abstained on all four follow-up jobs.** The stronger static rule found two provable alternatives, covering four conditional caller origins. The original first-choice static rule found neither. The checker and search space stayed fixed after the [M40 lock](https://github.com/lkgv/PythonStAn/commit/1b100d0850fdd6c036b8fb25e86781059aff0369).

| Method | First width guess with both flags false | Repair | Static result |
|---|---|---|---|
| Cache.get | 1 | Abstain | No disjunction proved |
| Cache.pop | Abstain | Abstain | No disjunction proved |
| Cache.pull | 2 | Abstain | Input default or a pair |
| Cache.peek | 2 | Abstain | Input default or a pair |

The two last methods reduce to identical model inputs. There are three distinct inputs in this round and four in the five-job M39 arity trial. Counting calls as independent examples would overstate the sample.

**Accounting across the recovered journal** compares the actual inference settings and messages after removing local experiment labels. All 1,500 attempts remain in the ledger. There are 1,456 distinct inputs and 26 groups of repeated inputs. Six groups have differing reply text. The 20 repeated selection groups have identical decoded targets, including two where a qualified name and an opaque identifier led to the same target. Four other groups belong to an earlier proof experiment. Three include different completion statuses.

The 44 requests following earlier identical inputs cost an estimated $0.020932212. They include planned comparison conditions. Deduplicating them would change the experiment. The journal totals 1,492 completed and eight truncated calls for an estimated $0.199572729. Keeping the $30 historical reserve and applying peak rates to this journal gives a combined provision of $30.397955418 under the $50 limit.

[Repair decisions](artifacts/v31/public/sentinel_model.csv) · [Repeated inputs](artifacts/v31/public/repeated_inputs.csv) · [Per-group attempt numbers](artifacts/v31/public/repeated_inputs_groups.csv) · [Model costs](artifacts/v31/public/api_accounting.csv)

## Milestone 40 · Trace four normal returns across two DiskCache modules

**An unknown width can still give a useful conditional proof.** With both metadata flags false, `Cache.peek` and `Cache.pull` either return the supplied default unchanged or build a pair. Four Deque methods pass a pair containing a sentinel and raise if they see that sentinel. When the intended method receives those arguments and the sentinel stays identical, a normal Deque result must come from the second field of the other exit.

| Caller | Masked call line in persistent.py | Callee | Value assignment in core.py |
|---|---:|---|---:|
| Deque.peek | 379 | Cache.peek | 1201 |
| Deque.peekleft | 405 | Cache.peek | 1201 |
| Deque.pop | 431 | Cache.pull | 1111 |
| Deque.popleft | 455 | Cache.pull | 1111 |

Each assignment calls `self._disk.fetch(...)`. The result identifies a call expression. Resolving the actual method that expression invokes remains a separate obligation.

Across 294 refused width queries on 29 production bodies, 774 structural checks found two such return relations. The four matching callers unpack eight fields. All four selected values have conditional origins. The initial static rule chose an unrelated width-one tuple in each producer. A stronger post hoc rule that scans just the returned displays finds both valid relations, equaling exhaustive search. Both controls precede the [four scheduled DeepSeek repairs](artifacts/v31/public/sentinel_schedule.json).

**Testing the premises** used 64 fresh caches per interpreter and repeated the measurements in a second process. The eight ordinary cases gave four verified reads and four expected guard exceptions. Replacing the sentinel during the inner call makes all four empty-cache wrappers return a stale sentinel. Changing one metadata default can instead return `None` on cache hits. Changing both gives a three-field result and an unpack exception. CPython 3.12.14 and 3.13.5 agree. None of those adversarial outcomes is credited as an ordinary return under the proof.

[Study design](artifacts/v31/public/sentinel_plan.md) · [Callers and premises](artifacts/v31/public/sentinel_calls.csv) · [Static controls](artifacts/v31/public/sentinel_rules.csv) · [Runtime trials](artifacts/v31/public/sentinel_observations.csv)

This is an optional conditional client. It changes no native verdict. Run `python -m scripts.v31.replay_sentinel` offline.

## Milestone 39 · Check five DeepSeek proposals against the static rule and caller defaults

**The static rule recovered all 16 verified widths without model calls.** On the [five locked DiskCache jobs](artifacts/v31/public/tuple_plan.md), DeepSeek chose the same ordered pair of flags as the syntax-based selector five times. The checker accepted 16 of 19 concrete proposals. DeepSeek correctly abstained once. Recomputing all widths for the proposed pairs adds nothing.

The order below is neither flag, tag alone, expiration alone and both. A dash denotes no prediction or no proof, as appropriate.

| Method | DeepSeek widths | Verified widths | Counterexamples with an explicit default |
|---|---|---|---:|
| get | 1, 2, 2, 3 | —, 2, 2, 3 | 4 |
| pop | —, 2, 2, 3 | —, 2, 2, 3 | 0 |
| pull | 2, 2, 2, 3 | —, 2, 2, 3 | 4 |
| peek | 2, 2, 2, 3 | —, 2, 2, 3 | 4 |
| peekitem | 2, 2, 2, 3 | 2, 2, 2, 3 | No default argument |

With both flags off, an empty cache can return the caller's default unchanged. Standard hit and miss trials expose the incorrect `get` prediction. In the **post hoc** experiment, supplying a scalar, `None`, or tuples of different lengths refutes all three rejected claims. None of the 60 accepted explicit-default cases disagreed with the proof. CPython 3.12.14 and 3.13.5 repeated the same outcomes. These repetitions test reproducibility. They describe the same five methods.

[Selections](artifacts/v31/public/tuple_model.csv) · [Every proposal](artifacts/v31/public/tuple_votes.csv) · [Every observation](artifacts/v31/public/tuple_stress.csv) · [API accounting](artifacts/v31/public/api_accounting.csv)

Run `python -m scripts.v31.replay_tuple_model` offline. The conditional client remains separate from native closure. The static tie rules out a model advantage on this panel.

## Milestone 38 · Prove return tuple widths and trace individual positions

**Two switches matter together.** DiskCache requests may ask for an expiration time, a tag, both or neither. Checking both Boolean values proves 14 widths beyond the implemented unconditional and one-flag checks. Thirteen survive a stricter comparison in which the other flag is already known to be Boolean. The distinction matters for `peekitem`. The one-flag interpreter can stop at an unknown truth value. Two different Boolean completions can still prove the same width.

| Source view | Bodies with tuple returns | Earlier tuple-type proofs | Fixed widths without flags | Bodies with a width under some setting | Sites with conditional transfers | Linked positions |
|---|---:|---:|---:|---:|---:|---:|
| Production | 29 | 14 | 22 | 27 | 27 | 60 |
| All files | 31 | 14 | 24 | 29 | 59 | 140 |

The earlier check establishes only the outer type. All 14 production bodies with that fact now also have widths. The 22 unconditional production summaries describe 52 field positions. The other two production bodies without any width are in Mezzanine. One has a possible fallthrough under our check, the other can return a non-display expression. WTForms and Furl have zero matching direct tuple-return bodies under this rule.

**What a caller can learn, given the body identity and a normal return**

- In PyJWT both the `header` target at masked line 116 and index 2 at line 138 come from the third element of the same four-element display at line 170.
- In `Disk.store`, every one of seven possible returns has four fields. Either the filename or the stored value is literally `None` in every row. Both fields can have a nonliteral source separately. Taking their independent Cartesian product loses the exclusion. Three masked production unpacks consume that layout.
- Arrow’s `_get_frames` has four width-three displays. Both caller unpacks retain the four possible origins of the third slot.

The caller relation is conditional. A spelling match does not establish dispatch, and a field position is not a new exact type. The 14 extra two-flag proofs have **no qualifying direct unpack or index use** with both explicit keyword premises in the locked source. Folding them into native gains would overstate the result.

### Independent checks and model comparison

Each CPython version ran five DiskCache methods under all four flag settings, with both cache hits and misses. Of 40 distinct calls, four empty `peekitem` calls raised `KeyError`. **All 28 covered normal results had the certified width and matched the required literal-None fields.** Eight normal results were outside the proof. For nine covered returns, `sys.setprofile` reported the enclosing transaction line during cleanup. A separate line trace recovered the executed return. Both 3.12.14 and 3.13.5 agreed on all recorded paths. Repetitions are controls, not additional samples.

A static frequency rule already selects `expire_time` and `tag` on all five eligible methods. It proves 16 of 20 selected settings. The [five-request schedule](artifacts/v31/public/tuple_schedule.json) and [comparison plan](artifacts/v31/public/tuple_plan.md) precede any new DeepSeek request. The maximum new reservation is $0.015012300. The static transfer alone supplies no evidence for a model-specific gain or a promotion.

[Project scores](artifacts/v31/public/tuple_proofs.csv) · [All guard combinations](artifacts/v31/public/tuple_proofs_queries.csv) · [Caller positions](artifacts/v31/public/tuple_proofs_uses.csv) · [Observed return lines](artifacts/v31/public/tuple_proofs_profiles.csv) · [Checker](pythonstan/tcb_core/gates/tuple_results_v31.py) · [Client](pythonstan/clients_and_eval/tuple_origins_v31.py)

Run `python -m scripts.v31.replay_tuple` to check the published evidence. Original source experiments use the masked files listed in `masked_inputs.json`. To collect fresh observations on the exact pinned DiskCache file, use the following optional commands with a private temporary directory, from the project root. Only the observation commands execute the external masked source.

```bash
out=$(mktemp -d)
masked=runs/v31/masked
for repeat in one two; do
  python -m scripts.v31.tuple_panel record "$masked" "$out/product-static/$repeat.json"
done
for py in python3.12 python3.13; do
  for mode in record trace; do
    dirs="one verify"
    if [ "$mode" = trace ]; then dirs="lines trace-verify"; fi
    for sample in $dirs; do
      env -i PATH=/usr/bin:/bin LC_ALL=C.UTF-8 "$(command -v "$py")" -ISB \
        scripts/v31/tuple_observe.py "$mode" "$masked/17/diskcache/core.py" \
        "$out/product-dynamic/$sample"
    done
  done
done
python -m scripts.v31.replay_tuple "$out"
```

## Milestone 37 · Make the conditional getter view available to clients

**All 36 comparisons reproduced.** We reran the three M34 configurations on six masked libraries without test code. Each of the 18 fresh solves supplied the same two read-only views. The input publication, proposals, types, calls, expression choices and resulting edge sets had to match the earlier experiment. Six additional H controls taken before typing the method adapter matched the H receipts byte for byte.

| Input graph | Public names, new lines / new witnessed pairs | All named getters, new lines / new witnessed pairs |
|---|---:|---:|
| H | 65 / 55 | 67 / 57 |
| S2 | 37 / 32 | 39 / 34 |
| O2 | 46 / 38 | 48 / 40 |

Here a line edge counts one caller, callee and source line. Multiple lines can refer to one caller–callee pair. The pair counts are the reproduced M34 production effects. They give no independent estimate of generalization and do not establish exact targets.

```python
from pythonstan.clients_and_eval.conditional_getters_v31 import conditional_getters

view = conditional_getters(output, public_only=True)
ordinary = view.original
conditional = view.added
all_pairs_with_lines = view.edges
```

Supply a completed `SessionOutput`. Omitting `public_only` enables all eligible named getters. The immutable view retains the original calls and emits only `HeuristicSeed` additions. Inspect `view.reads` for statement, declaration, member and receiver details. A missing publication or an inconsistent revision aborts the comparison. Direct reads require an open `self` parameter without rebinding. A conflicting property declaration or a shadowed name blocks an addition.

[Client](pythonstan/clients_and_eval/conditional_getters_v31.py) · [Replication checks](scripts/v31/getter_replication.py) · [18 receipts](artifacts/v31/public/getter_replication.json) · [Detailed effects](artifacts/v31/public/getter_view_effects.csv)

## Milestone 36 · Account for scheduled bodies without erasing their direct callers

**The optional event-loop view recovers all five whole-graph misses in the connected projection.** It adds two task owners, a gathered coroutine, a done callback and a possible async-generator shutdown visit. Each event cites a direct `asyncio.run` caller, an async coordinator and a target, with a source position in both callers. Both legs must already exist in the supplied graph. The added link means the outer frame may be an ancestor when the target runs. It gives no authority to delete a call, narrow a type or rule out a path.

| DynMicro arm | Target F1 | Whole TP / FP / FN | Whole F1 before → after |
|---|---:|---:|---:|
| Native | 96.00% | 489 / 8 / 15 | 97.19% → 97.70% |
| Connected static | 100.00% | 504 / 8 / 0 | 98.71% → 99.21% |
| Deliberate DeepSeek | 100.00% | 504 / 8 / 0 | 98.71% → 99.21% |
| Connected deliberate DeepSeek | 100.00% | 504 / 8 / 0 | 98.71% → 99.21% |
| Connected plain DeepSeek | 99.45% | 504 / 10 / 0 | 98.52% → 99.02% |

We designed this transfer after inspecting the M35 callers. Only four cases changed, and all five arms gained exactly the same five pairs. The original targets and static tie remain. No production improvement follows from these results.

### A separate check on 35 programs with two import spellings

We sealed both input graphs and the predictions before executing the 70 new examples. Two independent local graph builds agreed. CPython 3.12.14 and 3.13.5 agreed on every return and pair set. The two spellings are paired tests of import resolution. The table counts each fixture and helper once per interpreter.

| Root-to-helper view | Observed | Recovered | Extra | Missing |
|---|---:|---:|---:|---:|
| Direct graph only | 58 | 0 | 0 | 58 |
| Event view on the native graph | 58 | 36 (62.07%) | 0 | 22 |
| Event view with all helper links supplied to the coordinator | 58 | 40 (68.97%) | 0 | 18 |

The broader input recovers four generator-comprehension cases. The 18 remaining misses span nine patterns including local aliases, a previously constructed coroutine, conditional execution, another scheduling API and generators with multiple references or resumptions. Ten observations include both the coordinator and outer caller for the same target. Dropping a scheduling link merely because its outer caller was seen would lose information.

Use `loop_events(sources, pairs)` from [the optional client](pythonstan/clients_and_eval/asyncio_events_v31.py) with a mapping of module names to source text and normalized caller–callee pairs. The immutable result exposes `original`, `events`, `added` and `pairs`. [Study plan](artifacts/v31/public/scheduler_design.md) · [DynMicro](artifacts/v31/public/loop_events.csv) · [Event positions](artifacts/v31/public/loop_events_detail.csv) · [Every probe](artifacts/v31/public/loop_events_tests.csv).

`python -m scripts.v31.replay_loop` recomputes the transfer and checks stored outcomes without executing a target. For an optional fresh measurement in a disposable account with the dependencies installed, run the commands below from the checkout. Only the two `loop_observe` calls execute the fixed synthetic programs.

```bash
out=$(mktemp -d)
python -m scripts.v31.loop_native record "$out/native-1.json"
python -m scripts.v31.loop_native record "$out/native-2.json"
python -m scripts.v31.loop_forecast record "$out"
for py in python3.12 python3.13; do
  env -i PATH=/usr/bin:/bin PYTHONPATH="$PWD" LC_ALL=C.UTF-8 \
    PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 \
    "$(command -v "$py")" -B -m scripts.v31.loop_observe record "$out"
done
python -m scripts.v31.replay_loop "$out"
```

## Milestone 35 · Which Python frames account for the five remaining misses?

**All five missing whole-graph edges pass through the event loop.** We ran the bundled public synthetic cases twice each on CPython 3.12.14 and 3.13.5. The two snapshots within each interpreter matched byte for byte. All 161 trigger result hashes and all 504 normalized caller–callee pairs agreed across interpreters. Every required label at 791 sidecar coordinates appeared on both versions.

| Whole-graph discrepancy | Cases | Observation on both runtimes |
|---|---|---|
| 4 missing, 4 extra | D5 05, 11, 15 | Six external frames separate `main.entry` from the task, probe or callback. The graph attributes each callee to its scheduling function. |
| 1 missing | D5 14 | The consumer directly enters `row_stream` on line 9. A second visit at line 11 has eight intervening frames and maps to `main.entry`. |
| 2 extra | D2 13 | The normalized caller for the two callbacks is the enclosing `__or__` of a lambda. The graph also includes `__call__`. |
| 1 extra | D3 14 | The generated dataclass initializer is outside the case files. The profiler reaches `__post_init__` from `main.entry`. |
| 1 extra | D5 20 | Creating the generator never enters the body of `lazy_stream`. |

The original whole-graph score stays at **499 true positives, 8 extras and 5 misses**. Reassigning callers from the profiler would leak evaluation evidence into predictions. The public [residuals](artifacts/v31/public/cpython_profiles_residuals.csv) and [45 frame visits](artifacts/v31/public/cpython_profiles_frames.csv) let readers inspect those differences.

**Three of 1,801 recorded type coordinates changed.** D3 05, 10 and 16 iterate over a class namespace in a metaclass. The final value of the local `v` changes from a user function to the tuple at `__static_attributes__` on 3.13. The additional observer checked object identity and the final key where bound. All three [changes](artifacts/v31/public/cpython_profiles_changes.csv) fall outside the sidecar requirements.

### Checking the runtime evidence

`python -m scripts.v31.replay_runtime` checks the bundled snapshots and source digests offline. It never runs target programs. For fresh observation, use a clean disposable environment with the two named CPython builds and project dependencies installed. From the repository root, the following optional commands execute the bundled synthetic cases. They require a new output directory.

```bash
out=$(mktemp -d)
observe() {
  env -i PATH=/usr/bin:/bin LC_ALL=C.UTF-8 PYTHONPATH="$PWD" \
    PYTHONHASHSEED=0 PYTHONDONTWRITEBYTECODE=1 \
    "$(command -v "$1")" -B -m "scripts.v31.$2" record "$3"
}
for py in python3.12 python3.13; do
  observe "$py" profile_snapshot "$out/one"
  observe "$py" profile_snapshot "$out/two"
done
for py in python3.12 python3.13; do
  observe "$py" profile_context "$out"
done
python -m scripts.v31.replay_runtime "$out"
```

## Milestone 34 · Recover property reads that depend on a spurious recursive call

**A correct proposal can lower a pair score.** At three `asdict` calls in Furl the static ranker chose the enclosing method. DeepSeek selected the respective Path, Query and Fragment methods. We crossed these three choices on two fixed backgrounds. Removing the last self-call removed nine observed getter pairs in each of the six transitions. In every case the solver gained the correct raw dispatch. The graph lost between five and eight observed production pairs overall.

**A separate view can recover those reads without relying on the recursion.** We inspect direct reads from the original, open `self` parameter of a plain method. We require one visible property definition and refuse conflicting bindings. The optional view adds only heuristic alternatives. Applying the same rule to all sixteen Furl conditions made each of the six final switches worth exactly one additional production hit. The underlying points-to solution, exact graph and type records stayed unchanged by the view.

### Six libraries with the tests removed

We repeated the global solves and checked original publication and proposal identities before joining observations. S2 and O2 use the complete 363-request schedule. Production recall uses 1,412 observed pairs. Hits and exports below are distinct caller–callee pairs. A trace can confirm that a pair occurred without proving the particular inference that produced it.

| Arm | Original hits / exports | With getters | Recall before → after | Witnessed share | Mean targets per site | Extra supported / unwitnessed five-hop pairs |
|---|---:|---:|---:|---:|---:|---:|
| H · static | 595 / 2,262 | 652 / 2,319 | 42.14% → 46.18% | 28.12% | 1.139 → 1.147 | 37 / 15 |
| S2 · static selection | 703 / 2,490 | 737 / 2,524 | 49.79% → 52.20% | 29.20% | 1.155 → 1.160 | 34 / 6 |
| O2 · DeepSeek | 742 / 2,467 | 782 / 2,507 | 52.55% → 55.38% | 31.19% | 1.146 → 1.158 | 38 / 10 |

DeepSeek with getters gained 52 and lost 7 against equally treated static selection. Its 45 net additional hits came with 62 fewer unwitnessed direct exports, slightly lower site width and 292 more unwitnessed five-hop pairs. Both retained 535 exact hits and 2,923 closed type records. Neither arm gained a new certificate.

All 40 new O2 production pairs had a line witness. Furl supplied 30, DiskCache 8, WTForms 1 and Mezzanine 1. PyJWT and Arrow supplied none. Expression-level evidence was available for nine of the 40 and matched all nine. Restricting the client to public names by convention preserved 38 of the 40. The strong concentration in Furl and the extra indirect relations limit the conclusion to a development finding.

[Projection design](artifacts/v31/public/open_properties.md) · [Effects](artifacts/v31/public/getter_view_effects.csv) · [Fair selector comparisons](artifacts/v31/public/getter_view_pairs.csv) · [Three-choice design](artifacts/v31/public/recursive_seed.md) · [All sixteen cells](artifacts/v31/public/recursive_seed_cells.csv) · [Contrasts](artifacts/v31/public/recursive_seed_effects.csv)

## Milestone 33 · Recover two implicit property calls on DynMicro-160

**Whole-case F1 increased from 98.51% to 98.71%.** We added an opt-in source interpreter for built-in properties. It proved two additional invocations. The 59 successful invocations now account for 171 in-project pairs and 59 scalar returns. Every one matched the recorded execution. No observed function was classified as absent in those invocations. The other 101 cases keep the earlier predictions.

| Function-only projection over 160 cases | Target TP / FP / FN | Target F1 | Whole-case TP / FP / FN | Whole-case F1 |
|---|---:|---:|---:|---:|
| Earlier static with entry routing | 182 / 0 / 0 | 100.00% | 497 / 8 / 7 | 98.51% |
| New transfer over native edges alone | 168 / 0 / 14 | 96.00% | 484 / 8 / 20 | 97.19% |
| New transfer with static routing | 182 / 0 / 0 | 100.00% | 499 / 8 / 5 | 98.71% |
| New transfer with deliberate DeepSeek routing | 182 / 0 / 0 | 100.00% | 499 / 8 / 5 | 98.71% |
| New transfer with plain DeepSeek routing | 182 / 2 / 0 | 99.45% | 499 / 10 / 5 | 98.52% |

**The two new calls are implicit.** In D2-01, assigning `self.score` in the initializer calls the setter defined on line 13. Reading the same attribute in `main.entry` calls the getter on line 9. Both definitions have the same qualified name, so the evidence retains each definition line. In D3-13, class access calls the getter on the metaclass. The new client reads syntax and refuses partial interpretations. Its result applies only to the isolated no-argument invocation.

The remaining five missing whole-case pairs all have `main.entry` as their recorded caller. Four also appear under a different caller. The benchmark profiler walks the runtime stack to the nearest project frame, which can differ from the code that created or scheduled a coroutine. We keep all discrepancies in the score.

The property study was designed after inspecting these misses. Both strong selectors already saturate the primary target metric. **The strict model-superiority gate remains open.** Run `bash scripts/replay_v3_1.sh` for the case-by-case replay.

[Design and assumptions](artifacts/v31/public/descriptor_design.md) · [Scores](artifacts/v31/public/descriptor_entry.csv) · [Gains and remaining errors](artifacts/v31/public/descriptor_entry_residuals.csv) · [Checker](pythonstan/tcb_core/gates/finite_properties_v31.py) · [Client](pythonstan/clients_and_eval/descriptor_events_v31.py)

## Milestone 32 · Trace Furl’s apparent production gains to a test constructor and a redundant route

**A test input accounts for four production hits.** Milestone 26 replaced a constructor in `test_unicode` with one in `test_username_and_password` at masked line 942. We now isolate the added call from the removed one. Every control charged the original 200 verified proposals. Empty slots stayed empty. Five new global solves and two prior controls agree.

| Constructor forwarded in the two reserved slots | Forwarded | Production hits / exports | All-file hits / exports | New raw calls to `furl.remove` | New exact production hits |
|---|---:|---:|---:|---:|---:|
| Neither | 198 | 162 / 252 | 312 / 529 | 0 | 0 |
| Old only | 199 | 162 / 252 | 312 / 529 | 0 | 0 |
| New only | 199 | 166 / 256 | 322 / 540 | 3 | 0 |
| Both | 200 | 166 / 256 | 322 / 540 | 3 | 0 |

The new constructor accounts for all four observed production pairs on both backgrounds. Fourteen exported call records describe these pairs, all heuristic. None of the four pairs appears in the raw graph. These witnesses support the final caller–callee pairs, while leaving the inferred call sites unproven. Filtering endpoints to production code still lets a change in a test affect the score.

**One right answer can have zero downstream gain.** In a separate local experiment, choosing DeepSeek's `Fragment.remove` at masked line 1402 adds one direct production hit on each of four fixed backgrounds. Under static choices elsewhere, production hits rise from 145 to 146. Under model choices elsewhere, they rise from 148 to 149. Switching the role policy leaves both differences unchanged. Every run completes its 200 local visits. The alternative route via `Fragment.load` at 997 already reaches the same destination. Suppressing that receiver request makes the choice worth one additional five-hop destination from `furl.remove` on each of the two static-role backgrounds. Restoring the request brings the marginal five-hop gain back to zero. Exact hits and closed-type counts stay fixed within each contrast.

These are selected development cases. [Constructor design](artifacts/v31/public/entry_contrast.md) · [Call evidence](artifacts/v31/public/entry_contrast_calls.csv) · [Graph changes](artifacts/v31/public/entry_contrast_changes.csv) · [Local interaction](artifacts/v31/public/furl_local.csv) · [All four reversals](artifacts/v31/public/furl_local.json)

## Milestone 31 · Separate the CPU deadline from the choice of 200 local queries

**Longer queues help both selectors.** We held each arm's proposals fixed and increased the local CPU allowance from 60 to 300 seconds per project. Counts below are production caller–callee pairs over six projects. Hits are trace witnesses. A proposal can pass native admission and still fail to appear in the exported graph. Source counts exclude fallback hints. Each row has 1,200 scheduled queries over six projects.

| Arm | Visited | Hits / exports at 60 s | Hits / exports at 300 s | Witnessed source pairs exported | Newly exported source pairs |
| --- | ---: | ---: | ---: | ---: | ---: |
| H · static | 504 → 1,004 | 707 / 2,421 | 726 / 2,454 | — | — |
| A · model roles | 522 → 922 | 707 / 2,421 | 726 / 2,454 | — | — |
| S2 · static choices | 543 → 943 | 707 / 2,426 | 724 / 2,457 | 8 → 15 of 64 | 7 |
| O2 · DeepSeek choices | 553 → 887 | 716 / 2,423 | 729 / 2,449 | 18 → 22 of 82 | 4 |
| AO2 · both | 540 → 949 | 711 / 2,418 | 729 / 2,449 | 13 → 22 of 82 | 9 |

Of the nine AO2 recoveries, five are in WTForms, two in Furl and two in Arrow. Seven had a deferred proposal statement that advanced. Eight have confirming line evidence. H and A also export all nine at the longer deadline. Of 60 remaining AO2 misses, only two share a statement with outstanding work, both in Arrow. Finishing the 200 selected DiskCache queries in all five arms leaves production counts unchanged. These runs predate the type publication guard. **Each arm still has the same two known closed-type failures.** Treat these as budget diagnostics only.

**Which query got a slot also matters.** In a separate guarded Arrow experiment we exchanged one of 200 AO2 queries for a constructor call inside `Arrow.fromdatetime`. That raised production hits from 95 to 97 and whole-project hits from 461 to 490. Dropping the displaced call alone changed neither count. Removing the constructor from H cost 4 and 31 hits respectively. The exchange also added 231 production five-hop relations absent from the trace reference. The example was selected after diagnosis and cannot establish that a general constructor policy improves other projects.

Replay the [deadline comparison](artifacts/v31/public/cpu_delta.csv) and [paired Arrow interventions](artifacts/v31/public/arrow_swap_effects.csv) with `bash scripts/replay_v3_1.sh`. See the [single-query plan](artifacts/v31/public/single_queue.md) for the controls.

## Milestone 30 · Restore the standard-library inventory and cut offline replay CPU by 92%

**Run the offline reproduction with `bash scripts/replay_v3_1.sh`.** Use Python 3.12 and install PyYAML from the checked requirements. The default process now shares dependency imports across a fixed sequence of checks. `bash scripts/replay_v3_1.sh --isolated` gives each check a separate interpreter for diagnosis. Both modes reject unknown arguments, require assertions, unset provider variables and set the API budget to zero. A Python audit hook rejects ordinary socket operations during the checks. Use a separate sandbox for untrusted code.

**Replay cost.** We compared the two runners on the same published M26 snapshot with 43 checks and three trials per mode. All six outputs matched the original 225 lines byte for byte. Median user plus system CPU fell from 170.539 s to 13.199 s, a 12.92× speedup. Median wall time fell from 1,059.008 s to 88.043 s on a busy machine. These figures measure verification only. The new version runs 51 registered checks plus the initial integrity audit.

**Two checkout repairs.** The export filter dropped the stdlib model `stubs/stdlib/secrets.py` along with credentials. The reviewed source contains seven stub functions and a constant. The export now accepts this path only at its original digest. The first offline step verifies the full 46-module inventory in addition to the 23 frozen files. Loading the restored catalog preserved every earlier declaration and all transfer rules. None of the 366 masked development files directly imported the missing module.

The legacy empirical-gap tool expects an archive of raw PyCG runs. The repository now includes 1,881 project-specific fingerprints of the matched pairs for 26 projects. With the bundled archive absent, the tool verifies the index and the locked cohort. For detailed input it recovers names only from supplied observations and requires every expected match. A summary alone yields counts. Installation of the full archive takes precedence, and a missing custom archive still fails. No raw command transcripts or credentials were added. The same checkout repairs are on [Pyxis 2](https://github.com/lkgv/PythonStAn/commit/10da8975536215ceaf5a09a3e0e8c28664aa59f8) and [Pyxis 3](https://github.com/lkgv/PythonStAn/commit/18906c1469c8c6c422a1e66fb8ba529b89b910f4).

[Replay timing and digests](artifacts/v31/public/replay_cost.csv) · [Registry](scripts/v31/replay_all.py) · [PyCG receipt validation](scripts/pycg_evidence.py)

## Milestone 29 · DeepSeek gains 39 observed pairs on the complete stripped-tree schedule

**The lead over static rank one rose from 31 to 39 production pairs when the 65 additional decisions were available.** These are global solves on six development projects after physical removal of the test files. Observation data still come from the full projects. The comparison uses the same solver, source inventory, receiver policy and per-project limit for both selectors.

| Choice on all 363 tickets | Observed / exported | Unwitnessed | Recall | Witnessed share | Mean targets per caller and line | Exact-supported hits |
|---|---:|---:|---:|---:|---:|---:|
| Static rank one | 703 / 2,490 | 1,787 | 49.79% | 28.23% | 1.155 | 535 |
| DeepSeek | 742 / 2,467 | 1,725 | 52.55% | 30.08% | 1.146 | 535 |

DeepSeek gained 62 observed pairs and lost 23. Its net gains by project were Furl 16, DiskCache 12, WTForms 8, Arrow 2, Mezzanine 1 and PyJWT 0. The same numerators give 14.03% and 14.81% all-files recall against 5,009 observed pairs. Unwitnessed exports may be feasible.

The model selected 291 targets, including 174 agreements with static rank one, and declined 72. These counts precede admission. Static selection supplied 312 accepted source proposals and 665 fallbacks. DeepSeek supplied 247 and 729. Identical candidate budgets can give different fallback populations.

**What did the 65 extra decisions buy?** We swapped their answers while holding the earlier 298 choices fixed. Rows and columns use the same evidence throughout. The cells count production pairs.

| Choice on earlier requests | Extra decisions absent | Extra static | Extra DeepSeek | Effect of switching the extras |
|---|---:|---:|---:|---:|
| Static | 662 | 703 | 719 | +16 |
| DeepSeek | 693 | 739 | 742 | +3 |

DiskCache gained eight on either background. In Furl the switch gained eight on the static background and lost five on the model background. All other projects had zero net effect from this switch. Changing the earlier choices and expanding the schedule in opposite orders attributes an average +9.5 to the extra answers and −1.5 to the relative effect of having extra opportunities. Those are averages over two accounting orders. The observed change in the lead is eight pairs.

In Furl each corrected `load` target contributed one hit. The two `asdict` decisions added four and two on the static background. On the model background, either alone gained one, while correcting both lost seven. We verified all 32 Furl combinations and computed each marginal over all 24 orders. No individual choice has an intrinsic −3.5-hit cost.

**Limits.** Production endpoints supported by observed paths of at most five calls increased from 1,152 to 1,287. Unsupported endpoints also rose from 3,518 to 3,806. All 48 cells retained the exact edge tuples within each project. Both main selectors had 2,923 closed typed records. Only one record changed, from a list to a list of tuples for the captured `timeframes` in Arrow. No dynamic type label verifies that change. The original caller model still made eight negative claims, seven challenged by full-project runs. The M28 library policy withdrew all eight.

[Selection](artifacts/v31/public/complete_panel_arms.csv) · [Admissions and checks](artifacts/v31/public/complete_panel_checks.csv) · [Mixed decision design](artifacts/v31/public/supplement_grid.md) · [Both orders](artifacts/v31/public/extension_grid_paths.csv) · [Furl](artifacts/v31/public/extension_grid_marginals.csv) · [Closed records](artifacts/v31/public/extension_closed_rows.json)

## Milestone 28 · What a library can still say about unreachable methods

**The library client withdrew all eight negative verdicts per condition.** Seven conflicted with actual calls from the removed test drivers and one, `diskcache.djangocache.DjangoCache.has_key`, lacked a witness. Neither library policy kept a negative verdict. There is no remaining negative coverage to validate on this sample.

The closed-program analysis on the stripped trees has 270 original roots. Allowing hypothetical calls to public methods and module functions adds 1,203 possible entries. Including names beginning with a single underscore adds 120 more. Both expansions had the same effect on the eight disputed verdicts. No hypothetical call creates a positive, a raw edge, a type fact or a solver entry. The explicit client changes a negative to unknown only when a broader caller model removes its justification.

| Fallback control, six projects | Positive | Unknown | Negative | Conflicts with full-tree observations |
|---|---:|---:|---:|---:|
| Closed program | 283 | 1,098 | 8 | 7 |
| Public names and protocols | 283 | 1,106 | 0 | 0 |
| All named module functions and methods | 283 | 1,106 | 0 | 0 |

Across all six treatments, 33 distinct reruns reproduced the corresponding M27 publications. The typed client repeated the full results on the three affected projects under H. Use `assess_library(output)` on a settled session when callers may live outside the project. It records the first reason for each withdrawal. Escaped local functions, dynamic names and arbitrary reflection remain outside this model.

[Client](pythonstan/clients_and_eval/library_reachability_v31.py) · [Design](artifacts/v31/public/library_plan.md) · [All arms](artifacts/v31/public/library_entry.csv) · [Independent client checks](artifacts/v31/public/library_client_repeats.json)

## Milestone 27 · Seven library methods lose their only observed callers when tests are removed

**Removing test files cost 93 exact-supported production hits under both selectors.** The original full-tree analysis found 628. With the original source offers held fixed, the stripped trees yielded 535. The 93 losses were in DiskCache (58), Furl (27), WTForms (6) and Arrow (2), with zero offsetting gains. All six stripped configurations still had 2,923 closed production type records. Counting closed type records alone would have missed the call-graph change.

We physically omitted 118 masked Python files classified as tests. We verified the hashes of all 248 retained files before rebuilding each project. The 36 conditions took 33 distinct solves. In PyJWT the three static schedules were identical, as were the two DeepSeek schedules. We kept the same observations and the same two endpoint views. Every exported pair in a stripped run had two non-test endpoints, so the counts coincide. Recall uses 1,412 observed production pairs and 5,009 observed all-files pairs. The latter includes callers that are no longer in the input.

| Stripped input, global analysis | Hits / exports in either view | Production recall | All-files recall | Witnessed share | Unwitnessed |
|---|---:|---:|---:|---:|---:|
| H, fallback only | 595 / 2,262 | 42.14% | 11.88% | 26.30% | 1,667 |
| Static, fixed original offers | 686 / 2,479 | 48.58% | 13.70% | 27.67% | 1,793 |
| DeepSeek, fixed original offers | 719 / 2,453 | 50.92% | 14.35% | 29.31% | 1,734 |
| Static, 298 reusable requests | 662 / 2,438 | 46.88% | 13.22% | 27.15% | 1,776 |
| DeepSeek, 298 reusable requests | 693 / 2,419 | 49.08% | 13.84% | 28.65% | 1,726 |
| Static, all 363 requests | 703 / 2,490 | 49.79% | 14.03% | 28.23% | 1,787 |

**Which comparison answers which question?** With the full-tree choices fixed, removing the test files cost DeepSeek 75 net production hits, 65 of them in DiskCache. Recomputing the offers and retaining only the 298 original request identities cost a further 26. Static selection lost 87 and then 24. These changes depend on the order of interventions. Even with fixed offers, the native solver, fallback set and entry points may respond to the smaller tree.

On the same 298 requests, DeepSeek gained 53 hits and lost 22 for a net gain of 31 and had 50 fewer unwitnessed exports than static selection. That advantage breaks down as Furl +14, WTForms +10, DiskCache +4, Arrow +2, Mezzanine +1, PyJWT 0. Static selection with all 363 requests exceeded restricted DeepSeek by ten hits. The [locked completion experiment](artifacts/v31/public/complete_design.md) is needed for an equal comparison at that coverage.

**A library needs a caller model.** Every stripped configuration made eight negative reachability claims. Seven contradicted execution on the original tree. All seven also occurred under H. The incoming observed callers for these methods were exclusively tests. The mismatch is material if outside library clients are in scope. The traces cannot establish that these methods ran in the remaining program without outside callers. We retain the contradictions as measured and report them separately from closed-type and normal-exit failures.

| Project | Challenged methods under every stripped condition |
|---|---|
| PyJWT | `Algorithm.compute_hash_digest`, `PyJWS.get_algorithms`, `PyJWKClient.get_signing_key_from_jwt` |
| DiskCache | `Lock.locked` |
| WTForms | `Field.__html__`, `Label.__html__`, `UnsetValue.__nonzero__` |

The stripped analysis found no contradictions in 487 normal-exit or 339 closed-site checks per condition. Both denominators shrank. With tests included the checks covered 1,212 and 1,284 sites respectively. These runs support neither a general safety guarantee nor a claim of stronger exact support for a particular selector.

[Design](artifacts/v31/public/no_tests.md) · [File and request inventory](artifacts/v31/public/isolated_tree_inventory.csv) · [Per-project measurements](artifacts/v31/public/isolated_tree.csv) · [Changes by cause and view](artifacts/v31/public/isolated_tree_channels.csv) · [Safety coverage](artifacts/v31/public/isolated_tree_checks.csv) · [Every challenged method](artifacts/v31/public/isolated_tree_challenges.csv)

## Milestone 26 · One test-side proposal recovers four production pairs in Furl

**The four extra production hits all came from Furl.** We kept the 200-admission limit, the original candidate lists and the call guard. Within a window of up to 200 qualified fallback proposals we first considered distinct pairs of caller and top candidate. The solver still received the chosen proposals in their original relative order. We tested both selectors and both guards, for 24 new global runs. The question came from the Furl development results.

| Selector and order under the call guard | Production hits / exports | Recall | Witnessed share | Unwitnessed | All-files hits / exports |
|---|---:|---:|---:|---:|---:|
| Static, original | 773 / 2,617 | 54.75% | 29.54% | 1,844 | 2,641 / 6,552 |
| DeepSeek, original | 794 / 2,578 | 56.23% | 30.80% | 1,784 | 2,663 / 6,514 |
| Static, distinct first | 773 / 2,633 | 54.75% | 29.36% | 1,860 | 2,664 / 6,597 |
| DeepSeek, distinct first | 798 / 2,595 | 56.52% | 30.75% | 1,797 | 2,690 / 6,561 |

**The intervention trades work and extra exports for coverage.** With DeepSeek, 95 accepted fallback proposals changed. The window read 243 more routes and increased the number of distinct fallback pairs from 519 to 614. Five new production pairs appeared and one disappeared. WTForms traded one hit for another. The four Furl gains recover four of the five production losses previously seen when moving from line to call checks. The original Arrow loss remains. Under the line check alone, the same ordering lost one net production pair on both selectors.

**The selector comparison is a separate effect.** At the new order DeepSeek gained 41 production pairs and lost 16 against static, with 63 fewer unwitnessed exports. It added 90 net supported five-hop pairs and 91 more without witnesses. With tests included those counts changed by +166 and −161. Both produced 628 exact-supported hits in production and 2,396 overall. No checked negative, normal-exit or closed-type failures occurred. Coverage of the negative client was zero, so its clean result is vacuous here. The witnessed share measures trace overlap. An unobserved edge may be feasible.

**One exchange suffices on this background.** In 15 more Furl runs we exchanged each test-side proposal separately and then made all exchanges at fixed positions. With DeepSeek, changing only admission 197 from the constructor in `test_unicode` at masked line 891 to the constructor in `test_username_and_password` at 942 recovered all four production pairs. The other five substitutions recovered none individually. The static selector had seven exchanges with zero individual production gains. Applying all exchanges at fixed positions gave the same raw calls, types and exports as the stable order on both selectors.

The new test constructor coincided with three new raw calls to `furl.remove` at 960, 975 and 994. Its 14 new production exports reduce to four observed targets, the path, query and fragment properties and `__setattr__`. Every one carried heuristic provenance. A pair of production endpoints can depend on a test caller. An endpoint filter alone cannot isolate library behavior.

[Window design](artifacts/v31/public/breadth_plan.md) · [All comparisons](artifacts/v31/public/fallback_order.csv) · [Work](artifacts/v31/public/fallback_work.csv) · [Recovery](artifacts/v31/public/fallback_recovery.csv) · [Exchange plan](artifacts/v31/public/test_exchange.md) · [Individual substitutions](artifacts/v31/public/test_proposals_effects.csv) · [Set overlap](artifacts/v31/public/test_proposals_summary.csv)

## Milestone 25 · VerifyGate accepts both PyJWT paths from DeepSeek and rejects one Mezzanine result

**The stronger zero-token checker covered one more function than DeepSeek.** The 16 requests locked at [M24](https://github.com/lkgv/PythonStAn/commit/045d4f63a24416934bc899d7629d5a740b84db85) included all structural refusals. We used one call per function with thinking disabled, temperature zero and the same 1,024-token output limit. Fifteen calls returned complete JSON. One response for Mezzanine’s `form_processor` reached the token limit. That function has multiple returns and the checker refuses it independently. We kept it in the denominator.

| Source of proposals | Complete bodies / 16 | Verified paths / 14 | Always present | Conditional | Unknown on supported keys | Call origins |
|---|---:|---:|---:|---:|---:|---:|
| Exhaustive structural | 13 | 14 | 49 | 12 | 0 | 27 |
| DeepSeek, locked | 12 | 13 | 47 | 12 | 2 | 26 |
| DeepSeek, exploratory simplification | 13 | 14 | 49 | 12 | 0 | 27 |

**Why one result was lost.** DeepSeek got both PyJWT registry paths, including all 16 expression origins. It also matched all four Furl bodies. In Mezzanine’s `search_form` it supplied the correct entries `request` and `search_model_choices` under three different guards. Those branches change a local input to the computation. They leave the sources of the two dictionary entries unchanged. The contract requires a single path for this map, so all three proposals failed. The third row shows a retrospective test. We proposed one unconditional case only if every supplied field and position agreed across distinct guards. The original trusted checker reverified that proposal from scratch. Exactly one body qualified. This did not change the locked score.

**Decision.** The new proof language offers a client benefit. Structural enumeration covers this entire fragment more cheaply. We found no additional proof attributable to the provider, no change to native edges or exact types in either view and no basis for a promotion. The next cost-effective use of a model would need a proposal space that defeats the stronger enumeration control.

The 16 calls consumed 8,723 input tokens, including 3,328 cache hits, and 2,354 completion tokens. Estimated incremental cost was $0.002231634 with a $0.004463268 peak-rate bound. The private journal reproduced all 1,491 calls byte for byte, including eight truncated replies. The recovered ledger now estimates $0.198382689 total, bounded by $0.396765378 before a separate $30 allowance for missing prior records. The resulting accounting bound is **$30.396765378 of $50**. No follow-up model call was used to simplify the proposals.

[Per-request accounting](artifacts/v31/public/registry_requests.csv) · [Primary outcomes](artifacts/v31/public/registry_model_bodies.csv) · [Separate recheck](artifacts/v31/public/registry_recheck_bodies.csv) · [Cost ledger](artifacts/api_cost_ledger.csv) · [Cache audit](artifacts/v31/public/cache_audit.json)

## Milestone 24 · VerifyGate identifies which expression supplied a dictionary value

**A separate normal-return client proves 49 fixed keys and 12 conditional keys across 13 of 16 eligible functions.** The earlier structural checker found 33 fixed keys in six of these bodies. The new checker also identifies the value expression behind each key. These results apply at the instant a known body returns its fresh dictionary.

| Project | Bodies checked / eligible | Prior fixed keys | Fixed now | Conditional | Keys supplied by calls |
|---|---:|---:|---:|---:|---:|
| PyJWT | 5 / 5 | 10 | 19 | 12 | 16 |
| Furl | 4 / 4 | 23 | 23 | 0 | 10 |
| Mezzanine | 4 / 7 | 0 | 7 | 0 | 1 |
| Six projects | 13 / 16 | 33 | 49 | 12 | 27 |

Arrow, DiskCache and WTForms had no eligible functions. Three Mezzanine bodies remain open because of another return, unverified map access or escape. Across the 61 supported body/key queries, filtering the union of candidate value expressions by key leaves 61 positions out of 535. Among 77 queries with explicit branch evidence, 65 keys were present and 12 absent. It proved the absence of one deliberately missing key per supported body. This is a client result. The production and all-files graphs stay unchanged. An expression can call an unknown target.

**PyJWT.** The factory creates four entries and can add twelve more. For a key present only in the larger map, the answer depends on the branch. In four runs, with and without the optional dependency on original and masked trees, the initializer monitor identified the producing expression for 36 of 40 returned entries with zero conflicting locations. The remaining four instances had no Python initializer event. Deleting a key invalidated the lookup on that instance. A fresh call still included it. The public suite gave the same outcomes on both trees, with 248 passes, one skip and one expected failure each. No claim is carried to later lookups on a mutable attribute.

**Model comparison locked.** Static enumeration and checking took 11.56 ms of process time summed over the six project medians, excluding indexing and client queries. This establishes a strong zero-token control. All 16 request fingerprints are fixed before provider access. Their total reservation is bounded by $0.050485200. No model-specific finding is claimed at this milestone.

[Design](artifacts/v31/public/registry_plan.md) · [Request lock](artifacts/v31/public/registry_schedule.json) · [Source proof](artifacts/stage1_v3_1_blueprint.md) · [Results by function](artifacts/v31/public/registry_static_bodies.csv) · [Observed producer checks](artifacts/v31/public/registry_observations.csv)

Use `bash scripts/replay_v3_1.sh` for offline evidence checks. The optional Linux command `bash scripts/v31/check_registry.sh` fetches a pinned PyJWT tree and dependencies and reruns the four observations and two test suites in disconnected sandboxes. With the six masked trees available, `python -m scripts.v31.registry_source runs/v31/masked` regenerates the proof and checks every request hash.

## Milestone 23 · Checking individual calls recovers 20 witnessed pairs and exposes a scoring error

**The call guard improved direct recall but lost some downstream coverage.** The line guard blocked a proposal whenever another expression on the same line already had exact support. We tested a narrower rule that permits a proposal only at a unique open call with no exact target or exact edge. Twelve new global runs use the original 366 tickets, the same class representative and 200 admissions per project. All six projects are development data.

| Selector and guard | Production hits / exports | Recall | Witnessed share | Unwitnessed | All-files hits / exports |
|---|---:|---:|---:|---:|---:|
| Static, line | 756 / 2,567 | 53.54% | 29.45% | 1,811 | 2,639 / 6,519 |
| DeepSeek, line | 774 / 2,554 | 54.82% | 30.31% | 1,780 | 2,657 / 6,506 |
| Static, call | 773 / 2,617 | 54.75% | 29.54% | 1,844 | 2,641 / 6,552 |
| DeepSeek, call | 794 / 2,578 | 56.23% | 30.80% | 1,784 | 2,663 / 6,514 |

Against static selection under the new guard, DeepSeek gained 41 witnessed production pairs, lost 20 and emitted 60 fewer unwitnessed pairs. Against its own line control it gained 25, lost five and emitted four more unwitnessed pairs. Furl accounted for 14 of the net 20. At five hops the same intervention added 36 supported production destinations but lost 23 supported destinations across all files and added 250 unsupported ones. We keep the existing default.

**What the guard did.** Of the 72 previously blocked tickets, 63 had an eligible open call. Five already held an exact atom, three had ambiguous spans and one was closed or empty. Static selection admitted 63 and bound 62. DeepSeek admitted 40 and bound 39. The model had 33 raw and exported matches at the line, versus 15 for static selection. Only 19 of the 72 tickets had expression-level pilot coverage. On that subset the raw and exported span counts were seven and six. No exact edge rows or closed typed records changed between guards. Production exact-supported hits remained at 628.

**A pair can score at the wrong call.** In WTForms, `SessionCSRF.validate_csrf_token` calls `self.now().strftime(...)`. Two fallback proposals targeted `now`. On both selector backgrounds, keeping just the inner proposal gave a missing-argument error and no clock edge. Keeping just the outer proposal restored the line match at `strftime`. Keeping both or neither confirmed that the outer proposal alone controlled this score. The eight runs varied only these two receipts after verification. We retain the pair score and report its provenance separately. Distinguishing the two calls requires expression-level evidence.

See the [guard design](artifacts/v31/public/anchor_design.md), [admissions](artifacts/v31/public/anchor_admissions.csv), [paired outcomes](artifacts/v31/public/anchor_global.csv), [checks](artifacts/v31/public/anchor_global_checks.csv), [nested-call design](artifacts/v31/public/nested_design.md) and [statement evidence](artifacts/v31/public/nested_calls_statements.csv).

## Milestone 22 · A receiver check raises the DeepSeek advantage from 4 to 18 observed pairs

**DeepSeek found 18 additional production pairs with 13 fewer exports than static rank one.** This result covers all six development projects with local refinement off. The 36 runs pair two selectors and three receiver rules on the full masked trees. They use the original 366 tickets and line guard. Each selector keeps its own proposals fixed across all three rules.

| Selector | Receiver rule | Production hits / exports | Recall | Witnessed share | Unwitnessed | Mean width | All-files hits / exports |
|---|---|---:|---:|---:|---:|---:|---:|
| Static | Plain function | 695 / 2,417 | 49.22% | 28.75% | 1,722 | 1.1546 | 2,578 / 6,369 |
| DeepSeek | Plain function | 699 / 2,410 | 49.50% | 29.00% | 1,711 | 1.1532 | 2,582 / 6,362 |
| Static | Known instance only | 690 / 2,375 | 48.87% | 29.05% | 1,685 | 1.1554 | 2,573 / 6,327 |
| DeepSeek | Known instance only | 690 / 2,387 | 48.87% | 28.91% | 1,697 | 1.1551 | 2,573 / 6,339 |
| Static | Allow class representative | 756 / 2,567 | 53.54% | 29.45% | 1,811 | 1.1482 | 2,639 / 6,519 |
| DeepSeek | Allow class representative | 774 / 2,554 | 54.82% | 30.31% | 1,780 | 1.1485 | 2,657 / 6,506 |

Recall uses 1,412 production pairs or 5,009 all-files pairs. Width averages distinct targets per exported caller and line. Unwitnessed exports may include feasible calls. With the class representative, DeepSeek gained 26 witnessed production pairs and lost eight. It led in WTForms by six, Furl and DiskCache by four each, Arrow by three and Mezzanine by one. PyJWT tied. The two-sided paired signed-rank result is 0.0625, or 1.0 after Holm correction across the 40 exploratory tests.

**Why the binding matters.** Treating an instance method as a function left missing-argument errors at 153 of the 193 admitted model proposals. The class representative reduced that to eight. Requiring an already known instance installed zero methods in either selector. Allowing the representative lifted the static arm by 61 hits and the model arm by 75. Their difference of 14 measures the interaction on this workload.

| Ticket outcome | Static | DeepSeek |
|---|---:|---:|
| Selected among 366 | 366 | 285 |
| Matched a traced target on the line | 115 | 164 |
| Of those, blocked by the line guard | 15 | 34 |
| Of those 115 or 164, lacking a unique open call anchor | 32 | 35 |
| Admitted line matches | 68 | 95 |
| With both a raw target at the statement and an export at the line | 61 | 87 |
| Also absent from the plain-function control at that line | 55 | 75 |

The 224 static and 183 model raw emissions at admitted statements carried only heuristic provenance. A trace line may contain several calls. The stage counts describe tickets and cannot be added to the unique pair totals.

**Exactness stayed a constraint.** All six treatments retained the same exact edge records within each project, with 628 witnessed production pairs supported by exact edges. Both class-representative treatments had 2,923 closed typed records, one fewer than the plain controls. The return of `omdict1D._set` in Furl became open. In Arrow only the static arm widened `gather_timeframes.timeframes` from a list of tuples to a list. These two projects have no dynamic type labels. Each treatment checked 995 witnessed functions, 1,212 normal exits and 1,284 closed sites without a measured violation. It retained zero negative reachability verdicts.

[Results and rates](artifacts/v31/public/method_summary.csv) · [Project comparisons](artifacts/v31/public/method_changes.csv) · [Inference](artifacts/v31/public/method_inference.csv) · [Ticket progression](artifacts/v31/public/method_flow.csv) · [Changed type records](artifacts/v31/public/method_closed_rows.json) · [Safety and solver times](artifacts/v31/public/method_global_checks.csv)

Separately, all 65 [locked follow-up requests](artifacts/v31/public/supplement_accounting.csv) returned valid JSON. They consumed 58,779 tokens and an estimated $0.006718170. The SQLite audit replayed 1,475 responses, including 1,474 exact batch matches and one smoke reply. The original 1,410 ledger entries are unchanged. The combined upper allowance used is $30.392302110 including the $30 prior reserve. These new replies play no part in the table above.

## Milestone 21 · Fix the comparison before filling the DeepSeek cache gaps

**Removing test files changed the selection workload.** Only 298 of the 363 requests on rebuilt production trees had an exact previous reply. DiskCache alone accounts for 35 of the 65 gaps. Comparing selectors on the shared cache omits those opportunities and changes how much space remains for fallback.

| Project | Complete schedule | Reusable replies | Additional requests |
|---|---:|---:|---:|
| PyJWT | 4 | 4 | 0 |
| DiskCache | 80 | 45 | 35 |
| Arrow | 80 | 73 | 7 |
| WTForms | 62 | 55 | 7 |
| Furl | 57 | 44 | 13 |
| Mezzanine | 80 | 77 | 3 |
| **Total** | **363** | **298** | **65** |

This milestone fixes the [comparison and outcomes](artifacts/v31/public/complete_design.md) and [all request identities](artifacts/v31/public/complete_schedule.json) before the additional calls. It preserves the earlier 1,410 attempts and the offline comparison. The additional reservations sum to $0.1590972 at peak rates including the full input allowance. The full static control will be repeated, with the same fallback order and 200-admission limit as the model. All six projects have already informed development.

## Milestone 20 · Recover safely when an HTTP error body times out

A local HTTP 500 test exposed a second timeout while reading the error message. It escaped the live adapter and interrupted the caller. All eight new failure tests reproduced a problem on the preceding GitHub revision. All eight now pass. The wider adapter suite passed 25 tests in total and skipped two that require the independently staged DyPyBench PASS inputs.

The adapter closes the error response and keeps the status code, plus a daily quota marker when present. It reads at most 1,024 diagnostic bytes and omits the body from the recorded status. It keeps the existing retry limits. A broken response cannot populate the answer cache.

[Offline replay](scripts/v31/replay_transport.py) injects a timeout followed by a valid reply and a repeat of the request. It checks the token reservation, the cache and the number of attempts. A separate read-only audit matched 1,409 campaign responses and the smoke test with an unchanged SQLite database. This maintenance change made no model calls and changes no solver results.

## Milestone 19 · Three receiver checks change the value of one Furl answer

**Choosing `Fragment.remove` instead of `furl.remove` at line 1402 added one observed direct pair in all 16 comparisons.** On the static background it added 14 distinct production destinations within five supported calls when the three setter bindings were off. With all three on, it added none. The same choice on the DeepSeek background added at most one destination.

All 24 additional solver runs matched the [published count predictions](artifacts/v31/public/furl_factorial.md). They also reached exactly the destination sets reconstructed from the projected graphs. The eight earlier controls matched too. The earlier results helped design the projection, so only the 24 additional runs test the predictions prospectively.

| Other source choices | Three receiver bindings | Production hits / exports | All-files hits / exports | Production destinations from `furl.remove` | Supported pairs across production | Supported pairs across all files |
|---|---|---:|---:|---:|---:|---:|
| Static | Off | 141/231 → 142/232 | 305/524 → 306/525 | 3 → 17 | 269 → 283 | 1,215 → 1,236 |
| Static | On | 144/234 → 145/235 | 308/527 → 309/528 | 17 → 17 | 416 → 416 | 1,481 → 1,482 |
| DeepSeek | Off | 144/234 → 145/234 | 308/527 → 309/527 | 19 → 20 | 301 → 302 | 1,270 → 1,272 |
| DeepSeek | On | 147/237 → 148/237 | 311/530 → 312/530 | 20 → 20 | 435 → 435 | 1,511 → 1,512 |

Each arrow changes just the choice at 1402, from static to model. The bindings control the ordinary receiver checks for `Fragment.load`, `Path.load` and `Query.load`. Every proposal still goes through the native gate. All rows come from global analysis with local refinement off. A supported path uses only observed pairs, excludes direct observed destinations and may combine incompatible executions.

**The credit depends on the client.** Averaging the four changes over all 24 orders gives the model choice 5.17 of the 14 additional destinations on the static background. The three receiver checks share the remaining 8.83. For the whole production graph, they account for 141.83 of 147 additional supported five-hop pairs. Switching all four controls on also adds 98 unsupported production pairs on each background. With all other model decisions fixed, the average local contribution of line 1402 falls to 0.50.

**Only one of the four switches changed any type records.** In all eight DeepSeek-background comparisons for the Path setter at line 503, two records in `Path.add` gained alternatives and a third open record appeared. Every changed record remained open. No comparison changed the count of exact-supported direct hits, which stayed at 126 in production and 235 across all files. Each run checked 108 observed functions with zero retained negative verdicts. This trace has no type-inclusion labels.

[Actual vs projected](artifacts/v31/public/furl_projection.csv) · [All single changes](artifacts/v31/public/furl_switches.csv) · [Conditional contributions](artifacts/v31/public/furl_marginal.csv) · [Method](artifacts/v31/public/furl_attribution.md) · [Type evidence](artifacts/v31/public/furl_record_changes.json)

## Milestone 18 · Arrow recovers 29 observed pairs when the query list changes

**Which calls the solver investigates accounted for most of Arrow's lost hits.** With DeepSeek's source and role decisions fixed, switching to the static query list restored 29 of 31 lost all-files pairs and kept all six gains. The result exceeded the static control by four observed pairs on each view.

| Arrow treatment | Production hits / exports | Exact production hits | All-files hits / exports | Exact all-files hits | Local CPU seconds |
|---|---:|---:|---:|---:|---:|
| H, original static control | 93 / 282 | 84 | 486 / 882 | 477 | 519.5 |
| S2, static source choices | 91 / 269 | 78 | 457 / 838 | 444 | 443.4 |
| AO2, original DeepSeek decisions | 95 / 279 | 80 | 461 / 850 | 446 | 499.7 |
| AO2, static query list | **97 / 284** | **84** | **490 / 884** | **477** | 463.1 |

H and AO2 shared 178 of 200 natural queries. We found all 200 H descriptors in a separate 400-query AO2 pool. Each match required identical scope, instruction, line, query kind, observation, mode and target descriptor. The solver used its own objects and revision checks. All runs visited 200 queries, with no deferrals. The changed run also needs the H query list and the wider pool. Its measured CPU time leaves out the cost of acquiring the H list. These measurements establish a routing effect, with no claim of equal-cost deployment.

In the masked `Arrow.fromdatetime` body, statement 743 returns a call to `cls`. The static scheduler included that query at rank 95. AO2 missed it at 200 and ranked it 319th when recomputed with 400 slots. With the same initial query list the solvers visited it at different times, because the native dependency ordering also uses the graph. The query added 59 raw rows at H visit 56 and 55 at AO2 visit 128. The other 17 raw additions in H appeared in AO2's natural run as well. Of the 31 lost observed pairs, 24 appeared among the additions at H visit 56. This timing alone cannot tell how many pairs the individual query can recover.

**The static control still led on five-hop coverage.** The number of production pairs linked by observed hops rose from 54 to 71, short of H's 92. All-files support rose from 707 to 847, compared with 1,066 in H. The transferred run reached 58 production pairs through exact-supported hops and 688 on all files, tying H. The count of closed typed records remained 291 in production and 1,087 across all files. [Full scores](artifacts/v31/public/arrow_scores.csv) include open records and unsupported paths.

The two lost pairs left after transfer both start at `Arrow.span_range` and lead to `Arrow.range` and `Arrow.span`. Both selectors proposed these targets. The native method check recorded [IR or signature refusals](artifacts/v31/public/arrow_unrecovered.csv) for them. A correct name by itself cannot establish dispatch. The new graph has 187 unmatched production exports and 394 unmatched all-files exports, two fewer than H in each view. Unobserved pairs need further validation.

This is a post-hoc diagnostic. Both original instrumented runs reproduced 17 recorded signatures each. S2 timing is from the uninstrumented matched run. The transferred run has no independent negative-reachability audit yet. The [single-query controls](artifacts/v31/public/single_queue.md) include a separate repeat to check this.

[Experiment design](artifacts/v31/public/schedule_plan.md) · [Pair accounting](artifacts/v31/public/arrow_routing.csv) · [Query costs](artifacts/v31/public/arrow_effort.csv) · [Raw additions](artifacts/v31/public/arrow_focus.csv) · [Verification data](artifacts/v31/public/arrow_schedule.json)

## Milestone 17 · When a better direct call has no new downstream effect

**One Furl choice adds a direct hit in every comparison. Its indirect value depends on another call.** We changed a single answer at line 1402 of the masked Furl source and independently changed receiver binding on a call at line 997. Both selectors proposed `Fragment.load` at 997. Binding that method makes it available through the setter. The model's choice at 1402 reaches the same method in fewer calls.

| Other source choices | Receiver at 997 | Target at 1402 | Direct hits / exports | Five-hop destinations from `furl.remove` | Five-hop pairs from all production callers |
|---|---|---|---:|---:|---:|
| Static | Off | `furl.remove` | 143 / 233 | 16 | 383 |
| Static | Off | `Fragment.remove` | 144 / 234 | 17 | 384 |
| Static | On | `furl.remove` | 144 / 234 | 17 | 416 |
| Static | On | `Fragment.remove` | 145 / 235 | 17 | 416 |
| DeepSeek | Off | `furl.remove` | 146 / 236 | 19 | 402 |
| DeepSeek | Off | `Fragment.remove` | 147 / 236 | 20 | 403 |
| DeepSeek | On | `furl.remove` | 147 / 237 | 20 | 435 |
| DeepSeek | On | `Fragment.remove` | 148 / 237 | 20 | 435 |

The shorter route is `furl.remove → Fragment.remove → Fragment.load`. The other route is `furl.remove → furl.__setattr__ → FragmentCompositionInterface.__setattr__ → Fragment.load`. With both routes available, changing the target still added a direct hit but added zero five-hop destinations. Enabling the receiver request added **32 or 33 production pairs** across callers, depending on which route was already present. No supported pairs were lost. The setter binding also added 14 unmatched pairs with a static background and 16 with a DeepSeek background. The traces cover only some executions. Each hop in the supported count has observation evidence. These counts say nothing about whether a complete path executes together.

These eight global solves used 200 accepted proposals each and no local refinement. Five-hop counts exclude self and directly observed destinations. Exact-supported direct hits stayed at 126 and closed typed records at 149. There were 108 observed symbols checked and zero negative reachability verdicts per solve. Furl provides no type observations. The evidence is specific to this development example. The earlier 15-destination gain used a different receiver configuration. The [three-setter follow-up](artifacts/v31/public/furl_factorial.md) examines the rest of that difference.

[Intervention](artifacts/v31/public/furl_design.md) · [Receiver control](artifacts/v31/public/bridge_plan.md) · [Both views](artifacts/v31/public/furl_global.csv) · [Publication checks](artifacts/v31/public/furl_global.json)

## Milestone 16 · Can we skip requests that admission must reject?

**Yes. The same 238 eligible choices survived after we removed 72 of 366 DeepSeek requests.** Rebuilding the six masked source menus and decoding the original responses gave identical symbol tables, method request sets and fallback settings in all 18 project and receiver configurations. The surviving choices had 145 caller–callee matches and 130 line matches.

| Scheduled selector | Requests | Input + output tokens | Choices after shield | Pair matches | Line matches | Line share |
|---|---:|---:|---:|---:|---:|---:|
| Static first choice | 0 | 0 | 294 | 104 | 100 | 34.0% |
| Original DeepSeek | 366 | 329,946 | 238 | 145 | 130 | 54.6% |
| Check the shield first | 294 | 270,230 | 238 | 145 | 130 | 54.6% |
| Also take singleton candidates automatically | 191 | 201,533 | 258 | 145 | 130 | 50.4% |
| Instead abstain on singleton candidates | 191 | 201,533 | 155 | 78 | 65 | 41.9% |

The new [dispatch path](scripts/v31/selective_dispatch.py) defaults to checking the existing line shield before creating prompts. It preserves each project's original schedule and leaves skipped positions empty. A baseline Exact-tagged export on the same caller and line blocks ordinary source admission. Several expressions can share a line. The rule already screened out **34 line matches** from the original selector. Moving the check earlier maintains this limitation.

On the scheduled selector alone, the omitted receipts account for **59,716 tokens (18.1%)** and an estimated **$0.007321 (17.6%)** of the original $0.041505. Replaying the retained receipts attributed $0.034185 to them. With fixed output lengths and all input charged at uncached peak prices, the estimates are $0.102918 and $0.084287. A new batch may have different cache behavior. These are retrospective estimates. The historical ledger and the locked treatments are unchanged.

The singleton shortcut produced 20 additional choices with no observed witness. The default preserves the model's ability to abstain. Counts here measure eligible source choices, before solver admission, fallback or client export.

[Protocol](artifacts/v31/public/dispatch_plan.md) · [Project results](artifacts/v31/public/dispatch_scores.csv) · [Adapter equivalence](artifacts/v31/public/dispatch_replay.json)

## Milestone 15 · Do additional call edges help a caller reach the right code?

In the earlier 42 native control runs, DeepSeek added **27 production caller–destination pairs within five calls** on paths composed entirely of observed edges. Over half the gross gain depended on a single Furl edge. These were the original runs with default local CPU cutoffs, before the receiver and type-guard changes. H executed 582 local slices and AO2 executed 621. Use this study to understand graph behavior. The controlled comparison uses the separate matched runs.

| Files | Depth | Reference pairs | Each hop observed H → AO2 | Exact-supported H → AO2 | Unmatched H → AO2 |
|---|---:|---:|---:|---:|---:|
| Production | 3 | 3,775 | 942 → 957 | 889 → 897 | 2,786 → 2,793 |
| Production | 5 | 6,185 | 1,197 → 1,224 | 1,139 → 1,147 | 4,043 → 4,050 |
| All | 3 | 18,166 | 4,928 → 4,955 | 4,351 → 4,359 | 11,286 → 11,297 |
| All | 5 | 37,001 | 6,917 → 6,945 | 6,185 → 6,193 | 18,167 → 18,192 |

Every arm starts from the same 683 production callers or 2,284 all-file callers with observed outgoing edges. We exclude the caller itself and every directly observed destination from the endpoint score. We keep those edges for traversal. In the strict column each hop must belong to both graphs. Exact support additionally requires the analyzer's Exact tag on each edge. Unmatched endpoints are outside the observed graph at that depth. These graphs combine observations across executions. No complete path, absence of an edge or false positive is inferred from the traces alone.

**Five-hop sensitivity.** AO2 gained 28 production pairs and lost one. For 25 gains, adding a single observed edge missing from H made the destination reachable. Removing that edge from AO2 lost the destination. Adding `furl.remove → Fragment.remove` accounted for 15 of the gains, all from one caller. Two more came from `FanoutCache.reset → Cache.reset` and two from `Arrow.humanize → Locale.describe`. WTForms accounted for the other nine gains and the loss.

The three gains that needed multiple changes were all in WTForms. Two reached the translation code through `Field.gettext`. The third followed `FieldList.process → FieldList._add_entry → Field.process`. Edge additions and removals in these fixed graphs measure sensitivity. They cannot establish the effect of changing the prompt or the solver.

[Endpoint definition](artifacts/v31/public/client_design.md) · [Seven controls](artifacts/v31/public/indirect_native.csv) · [Single-edge study](artifacts/v31/public/edge_effect_native.csv) · [Edge evidence](artifacts/v31/public/indirect_edges_native.json)

## Milestone 14 · What a nested dictionary proof can establish

**VerifyGate can answer 25 additional nested key queries in Furl under explicit call assumptions.** All 25 paths appeared in independently observed return values. The broader static search found the same proofs as DeepSeek. A checker restricted to outer types cannot decide whether a particular key exists.

For example, on the branch where `furl.asdict` calls the indexed `Fragment.asdict` and that method calls the indexed `Path.asdict`, the fresh result includes `["fragment"]["path"]["segments"]`. If either dispatch may differ, the answer stays open. The theorem expires on mutation. No call target is inferred from a coincident name.

| Rechecked proposal source | Fresh dictionary bodies | Direct keys | Two components | Three components |
|---|---:|---:|---:|---:|
| Outer types only | 0 | 0 | 0 | 0 |
| Structural enumeration | 6 | 33 | 18 | 7 |
| DeepSeek first pass | 5 | 26 | 18 | 7 |
| DeepSeek after the earlier repair | 6 | 33 | 18 | 7 |

The counts use the original 114 masked production bodies. The first row counts bodies with a **verified key set**, so a proof of the type `dict` alone earns no credit. All nested paths are from two Furl roots. The extra seven direct keys recovered during repair were in PyJWT. Removing a required premise or allowing an unknown override left all the corresponding questions open.

**Independent witness check.** The same nine top-level and nine child returns appeared on the original and annotation-stripped Furl trees. Looking up keys on these results agreed on 112 present cases, including 39 nested ones, and 29 deliberately missing ones per tree. There were zero conflicts. These counts include repeated queries on the same returns. They measure the observed shapes. The tests themselves need not execute every subscript.

All four upstream dictionary tests passed on both trees. Python 3.9.16 passed all 77 tests. Python 3.12.14 passed 74 with and without observation. In both 3.12 runs, `test_hosts` and `test_netloc` raised URL-parsing errors and `test_odd_urls` failed an assertion. The repository replay checks these outcomes explicitly. The optional upstream run, `bash scripts/v31/check_path_tests.sh`, fetches public inputs, uses isolated Linux namespaces and exits with status 17 if the recorded upstream failures recur.

The study is exploratory and follows inspection of the source and tests. It leaves native types, edges and the promotion decision unchanged. [Proof](artifacts/stage1_v3_1_blueprint.md) · [Design](artifacts/v31/public/path_design.md) · [Premises](artifacts/v31/public/path_premises.json) · [Paths](artifacts/v31/public/path_totals.csv) · [Witnesses](artifacts/v31/public/path_witnesses.csv) · [Compatibility](artifacts/v31/public/path_compatibility.csv)

## Milestone 13 · One project-wide decorator check per build

The analyzer now checks for changes to Python’s `functools` once within each construction of the global constraints. It used to rescan the project as it visited each scope. The new check is private to a single build. Rebuilding after a source change or switching indexes requires a fresh check.

**Constraint construction used 61.5% less CPU** across the six projects, summing each project’s median of three fresh processes per version. In all 36 runs, the ordered constraints, atoms, slots and open ports matched the earlier publication. The table gives process CPU seconds.

| Project | Original | One scan | Change |
|---|---:|---:|---:|
| PyJWT | 9.603 | 2.713 | -71.7% |
| DiskCache | 11.344 | 8.566 | -24.5% |
| Arrow | 81.795 | 17.988 | -78.0% |
| WTForms | 6.093 | 5.569 | -8.6% |
| Furl | 4.011 | 4.598 | +14.6% |
| Mezzanine | 15.923 | 10.116 | -36.5% |
| Dev-6 | 128.769 | 49.549 | -61.5% |

Arrow accounts for 80.5% of the saved time. Excluding Arrow, the reduction was 32.8%. Furl ran slower in all three pairs. Five of six project medians improved, with an exact two-sided signed-rank p of 0.09375. These findings describe the development projects. The 18 pairs are repeated measurements of six projects.

The sum of medians for the front end, root discovery and construction measured together fell from 211.76 to 129.14 seconds. That timing ends before fixpoint solving. It excludes provider inference, interpreter startup and evidence checks. The full solver comparison has separate measurements.

[Design](artifacts/v31/public/construction_design.txt) · [Every trial](artifacts/v31/public/construction_times.json) · [CPU and wall times](artifacts/v31/public/construction_cost.csv) · [Ordered outputs](artifacts/v31/public/constraint_receipts.json)

## Milestone 12 · What the type safety guard costs

We compared the original and guarded type views on **the same solver state** in 24 runs. The guard removed all eight observed contradictions at six distinct locations. It changed the open or closed classification while preserving inferred types and observed coverage. Earlier scores remain available.

| Native configuration | Closed production records | Closed all-file records | Observed closed sites | Contradictions |
|---|---:|---:|---:|---:|
| Minimal B | 2,986 → 2,925 | 6,620 → 6,526 | 1,344 → 1,284 | 4 → 0 |
| Uniform U | 2,986 → 2,925 | 6,633 → 6,520 | 1,354 → 1,284 | 0 → 0 |
| Static H | 2,987 → 2,924 | 6,634 → 6,519 | 1,355 → 1,284 | 2 → 0 |
| DeepSeek choices AO2 | 2,987 → 2,924 | 6,634 → 6,519 | 1,355 → 1,284 | 2 → 0 |

**The two production errors also occur in the static control.** Both H and AO2 reported only a string for `Cache._sql.self` in DiskCache and a list for `BaseForm.__contains__.name` in WTForms. Observations included a Cache and a string respectively. B's four errors were in WTForms test helper `DummyField.__init__`. Its parameters `data`, `id`, `label` and `name` had been closed to None. Every affected formal had an incomplete caller set. The H and AO2 errors also relied on heuristic evidence.

Both H and AO2 withdrew the same 115 records. Of these, 71 had dynamic observations. Two contradicted the old prediction and 69 had no observed contradiction. The other 44 lacked coverage. Uniform U also gave up 70 observed closures without a detected contradiction. This is the precision cost of withholding unsupported certificates.

These are global analyses without local refinement or the new receiver adapter. All six projects supply source. Only PyJWT, DiskCache and WTForms supply dynamic type observations, including 1,212 normal exits per treatment with zero flagged. Closed records use the recovered counting rule. They cannot settle the historical exact-type gate.

[Counterexamples](artifacts/v31/public/type_counterexamples.csv) · [All withdrawals](artifacts/v31/public/type_withdrawals.json) · [Aggregate cost](artifacts/v31/public/type_guard_summary.csv) · [Observed coverage](artifacts/v31/public/inclusion_dev6.csv) · [Per-project type counts](artifacts/v31/public/types_dev6.csv)

## Milestone 11 · Checking every input file and masked call location

The production index deliberately skips tests. An audit of the two solver checkouts separately verified every Python file against its upstream pin, then compared the masked file digests across the checkouts. **All 366 files matched.** The source file count happens to equal the number of scheduled calls. They are separate populations.

| Project | Python files | Scheduled calls | One instruction at the same scope and span |
|---|---:|---:|---:|
| PyJWT | 27 | 4 | 4 |
| DiskCache | 36 | 69 | 65 |
| Arrow | 22 | 80 | 80 |
| WTForms | 76 | 80 | 80 |
| Furl | 9 | 53 | 53 |
| Mezzanine | 196 | 80 | 80 |
| **Total** | **366** | **366** | **362** |

The four [exceptions](artifacts/v31/public/outside_scopes.csv) are calls inside DiskCache comprehensions. Three generator expressions lower to a single opaque operation per expression. The other call, `shard.stats`, has two instructions with the same offsets in a nested list-comprehension scope. No nearby instruction is credited. All four were either protected by the closed-site rule or had no model choice. The remaining 362 coordinates still need a valid open target for admission.

With Python 3.12 and the replay dependencies installed, the following commands fetch pinned public sources, strip annotations and repeat the file and instruction checks without a model call.

```sh
bash scripts/v31/get_sources.sh --all
export PYTHONHASHSEED=0
python -m scripts.v31.input_audit --sources
python -m scripts.v31.proposal_spans
python -m scripts.v31.replay_coordinates
```

[File digests](artifacts/v31/public/masked_inputs.json) · [Instruction coordinates](artifacts/v31/public/proposal_spans.json) · [Coverage](artifacts/v31/public/source_coverage.csv)

## Milestone 10 · A soundness fix for chained assignment

Python evaluates the right-hand side once, then writes assignment targets from left to right. The following function returns a self-referential list. The previous joint verifier incorrectly certified that it returned `x`.

```python
def overwrite(x, y):
    r = r[0] = left, right = [x, y]
    return left
```

The verifier now discards element facts for an unpacking target that follows another assignment target. This also handles a descriptor that changes the list and a tuple containing a mutable list. The first unpack and direct name copies retain their proofs. A loop that relied on an invalid element identity loses its invariant in the first round and its return proof in the next.

Seven new tests reproduced the problem. All thirteen new tests and all 26 earlier verifier tests pass after the fix. Rechecking all 114 bodies and seven repair requests preserved the published 102 structural, 65 first-pass and 68 repaired clauses. This change affects the conditional proof client. It has no effect on native points-to sets or the running matched comparison.

Run `python -m scripts.v31.replay_assignment` to check the examples offline. [Proof revision](artifacts/stage1_v3_1_blueprint.md) · [Regression tests](tests/unit/tcb_core/test_chained_transfer_v31.py)

## Milestone 9 · Native analysis survives cyclic attribute aliases

The resolver for standard-library hooks used to recurse indefinitely on assignments such as `callback = callback.run` followed by `callback(value)`. MoviePy's `mask_and` and `mask_or` both triggered this path at line 34 of their public revision. In each function a local could be rebound through one of its own attributes. This happened while constructing the global constraints, before any model participation.

The resolver now walks the aliases iteratively and returns unknown on a cycle. Tests cover a self-reference, a longer cycle, local shadowing, marker propagation and a finite 2,000-link chain. The small native case keeps the call target and result open. The public MoviePy revision now completes global analysis. All 527 tests in the global-analysis directory passed.

On the six masked development projects the ordered fingerprints before and after the change agreed for **327,003 constraints, 23,056 atoms, 285,671 slots and 22,851 open ports**. The trusted change and its termination argument are in the [boundary ledger](artifacts/TCB_DECOUPLING_LEDGER.md). A source-only check is available after fetching the six pinned projects.

```sh
bash scripts/v31/get_sources.sh --all
PYTHONHASHSEED=0 python -m scripts.v31.constraint_receipts
```

### Historical replay still has a gap

The staged DyPyBench manifest and its working-tree overlays are missing. An independent comparison of eight public revisions recovered the 28 PureLLM source chunks byte for byte and all six OpenSeed open slots. Three OpenSeed references use files whose bytes differ from the archived fixture. None of the 34 current requests has its archived fingerprint. This affects the old `recorded-v2` comparison. The separate DeepSeek journal continues to replay.

[Source comparison](artifacts/v31/public/upstream_probe.json) · [Construction fingerprints](artifacts/v31/public/constraint_receipts.json)

With the Python test dependencies installed, `bash scripts/v31/check_archived_sources.sh` repeats the upstream comparison using Git. It analyzes the public project sources without running their tests. It cannot replace the original staged provenance or remove its two test skips.


## Milestone 8 · Checking the actual line and call expression

A caller can invoke several targets on different lines. The six-project selector comparison credits a target only when the **same caller and source line** have a witness in this check. All 366 scheduled calls mapped to the original source. Of these, 243 lines had a project-local witness and 187 had a witnessed candidate from the ranked menu. Calls without witnesses stay in the denominator.

| Project | Scheduled | Lines witnessed | Static matches | DeepSeek matches | Net |
|---|---:|---:|---:|---:|---:|
| PyJWT | 4 | 3 | 0 | 2 | +2 |
| DiskCache | 69 | 50 | 13 | 18 | +5 |
| Arrow | 80 | 43 | 24 | 32 | +8 |
| WTForms | 80 | 78 | 48 | 53 | +5 |
| Furl | 53 | 49 | 18 | 46 | +28 |
| Mezzanine | 80 | 20 | 12 | 13 | +1 |
| **Total** | **366** | **243** | **115** | **164** | **+49** |

DeepSeek gained 50 line matches and lost one. Furl supplies 28 of the 49 net gains. The model still leads by 21 without Furl. Both static-order and reversed menus scored 95 on the 236 calls with multiple targets, exchanging one win each. Lookup scored 94 versus 89 without it. The two-sided exact Wilcoxon signed-rank test for the main contrast gives 0.03125 before correction and 0.09375 after Holm correction across all three comparisons. These are exploratory results on six development projects.

**The three pilot projects support a stricter check.** In independent, network-isolated test runs, CPython reported start and end lines and columns for dispatch. Among 153 scheduled tickets, 128 had direct witnesses at the expression and 77 had a candidate matching that expression. Requiring that exact span gave 72 DeepSeek hits against 60 static. The model recovered 13 of 17 available rank-one misses and lost one. These selected targets still require native admission and propagation.

[Per-project evidence](artifacts/v31/public/line_contrasts.csv) · [Paired tests](artifacts/v31/public/line_sensitivity.csv) · [Pilot expression matches](artifacts/v31/public/pilot_sites.csv)

Run `bash scripts/replay_v3_1.sh` for the offline checks. For optional independent validation on Linux with CPython 3.12, Git and Bubblewrap, run `bash scripts/v31/check_pilot_lines.sh`. It fetches pinned public source and test dependencies and runs the upstream tests in temporary disconnected namespaces. The dependency bootstrap needs network access. Test events are used only after selection. The script compares site-level outcomes with the recorded evidence and never contacts a model.


## Milestone 7 · What changes when candidates move?

DeepSeek selected an observed caller–callee pair on **107 of 236** scheduled production calls with multiple candidates. Static rank one scored **49**. In the 70 menus where rank one missed and another candidate matched, the model found 59. It lost one of the 49 static hits. Of all 236 decisions, 84 agreed with rank one (35.59%). Among the 195 nonempty choices, agreement was 43.08%.

| Menu presented to the model | Selected | Pair hits | First item chosen | Matches static rank one |
|---|---:|---:|---:|---:|
| Canonical opaque identifiers | 195 | 107 | 49 | 84 |
| Static order | 194 | 108 | 90 | 90 |
| Reversed static order | 199 | 108 | 34 | 89 |
| Canonical, no source lookup | 198 | 102 | 47 | 82 |

Reversing the order changed 20 decisions. Nine switched between two selected targets. The other eleven switched to or from abstention. Each order won one hit against the other. The equal totals therefore hide some sensitivity. The 221 calls outside the diagnostic panel gave 96 forward and 97 reversed hits. Source lookup gained six and lost one compared with the same canonical display without lookup. These are paired development measurements. Shared callers, fixed source revisions and reused identical requests limit inference.

**A caller can invoke the same target on several lines.** Across all 213 scheduled Anchor-3 tickets, 54 of 58 static pair matches and 91 of 104 model matches had a witness at the mapped line. Restricting to the 100 witnessed lines with exactly one call starting there gave 44 static and 81 model matches, counting abstention as a miss. An unwitnessed target may still be possible.

[Scores by project](artifacts/v31/public/order_scores.csv) · [Paired changes](artifacts/v31/public/order_pairs.csv) · [Line witnesses](artifacts/v31/public/line_alignment.csv) · [Request accounting](artifacts/v31/public/api_accounting.csv)

Run `bash scripts/replay_v3_1.sh` to check the published evidence offline. To regenerate all 944 request fingerprints and recheck selected targets against the pinned public code, run `bash scripts/v31/get_sources.sh --all` followed by `python -m scripts.v31.order_sources`. No model key is needed. The separate native study remains locked to the original choices.


## Milestone 6 · Where static analysis catches up

**Static and DeepSeek tie on the 160 DynMicro cases.** The extended checker proves 57 complete invocations, up from 39. All 165 function pairs and 57 scalar return values under those proofs matched. The other 103 cases retain their prior predictions.

| Entry treatment | Target hits / extras / misses | Target F1 | Whole-case hits / extras / misses | Whole-case F1 |
|---|---:|---:|---:|---:|
| Earlier strongest static and DeepSeek | 182 / 6 / 0 | 98.38% | 496 / 14 / 8 | 97.83% |
| Extended transfer alone over native routing | 167 / 1 / 15 | 95.43% | 481 / 9 / 23 | 96.78% |
| Extended static or DeepSeek with combined events | 182 / 1 / 0 | 99.73% | 497 / 9 / 7 | 98.42% |
| Extended static or DeepSeek with separate allocation events | 182 / 0 / 0 | 100.00% | 497 / 8 / 7 | 98.51% |

The last row uses a post-hoc, function-only projection. A dynamic class created by the three-argument form of Python’s type constructor is absent from the benchmark’s static class table. The native graph reports a real allocation. The new client reports it separately and retains calls to explicit initializers. That changes one target score. The model has no lead over the strongest static competitor, so the 57-project evaluation remains on hold.

The companion entry client can answer an argument query with one bit of context. It separates calls with fully proved arguments and leaves the unsplit native result intact for all others. Its results concern entry bindings only. We have locked a new eight-arm Dev-6 comparison with at most 200 queued refinement queries and a 3,600 second process CPU guard per local run.

[Per-case receipts](artifacts/v31/public/extended_entry.json) · [Matched design](artifacts/v31/public/matched_design.json) · [Entry proof obligations](artifacts/stage1_v3_1_blueprint.md) · [Research notebook](artifacts/RESEARCH_NOTEBOOK.md)

Run `bash scripts/replay_v3_1.sh` for the offline replay. No credential or external project checkout is needed.

## Milestone 5 · A native receiver experiment and a type safety fix

**WTForms has 282 observed production pairs.** When the same DeepSeek decisions were bound as open methods, observed pairs went from 83 to 119. Most of the improvement was also available to static selection. The global solver ran without local refinement or policy changes. The adapter was the only change within each pair.

| Source selector | Receiver handling | Hits / exports | Observed share | Unwitnessed | Exact-supported hits | Mean targets per exported site |
|---|---|---:|---:|---:|---:|---:|
| Static Top-1 | Plain symbol | 82 / 319 | 25.71% | 237 | 46 | 1.2641 |
| Static Top-1 | Open method | 113 / 370 | 30.54% | 257 | 46 | 1.2242 |
| DeepSeek | Plain symbol | 83 / 317 | 26.18% | 234 | 46 | 1.2660 |
| DeepSeek | Open method | 119 / 369 | 32.25% | 250 | 46 | 1.2242 |

With open methods, DeepSeek gained nine observed pairs over static and lost three. Of 200 suggestions including fallback, the gate admitted 196 for static selection and 197 for DeepSeek. The one-change test starts with the static list. Replacing just `CSRF.generate_csrf_token` with `SessionCSRF.generate_csrf_token` gained the selected edge and three further calls to `now`, `session` and `time_limit`. It lost the observed edge to the base method. Reversing that single choice in the model arm regained the base edge and lost all four other pairs. This post-hoc diagnostic explains a specific mechanism on development data.

[Two views and all three receiver rules](artifacts/v31/public/method_wtforms.csv) · [Native checks](artifacts/v31/public/method_wtforms_checks.csv) · [Single-choice comparison](artifacts/v31/public/method_swap.csv) · [38 reviewed requests](artifacts/v31/public/transcript_review.md)

### Why the type fix matters

In the original adaptive runs, DiskCache's `Cache._sql.self` was marked closed over strings and WTForms' `BaseForm.__contains__.name` over lists. Both relied on heuristic-only arguments with zero attached open ports. Both occurred in the zero-token adaptive control. Removing five and four respective fallback suggestions cleared each error. Reintroducing only those suggestions reproduced it. Type publication now preserves an open boundary for unsupported heuristic atoms and for formals with incomplete caller coverage.

The same-state comparison on both global adaptive controls reduced closed, typed production records from 725 to 700. Closed checks at observed coordinates across all files fell from 918 to 860 and violations from two to zero. The reduced coverage matters. Four additional test-only default-argument failures in the minimal WTForms control were also withdrawn. This is a local audit result. It cannot certify all Python code.

[Seed interventions](artifacts/v31/public/seed_interventions.json) · [Matched type audit](artifacts/v31/public/inclusion_pilot.csv) · [Coverage cost](artifacts/v31/public/types_pilot.csv)

### Replay

Run `bash scripts/replay_v3_1.sh` offline. The command includes a small native binding reproduction. For the actual WTForms graphs, install the Python 3.12 evaluation dependencies and run the following commands in a clean checkout.

```sh
bash scripts/v31/get_sources.sh
PYTHONHASHSEED=0 python -m scripts.v31.replay_receiver 28.S2.coarse 28.O2.coarse 28.S2_swap.coarse 28.O2_swap.coarse
```

The first command obtains pinned public sources. The second uses a label-free decision file and checks the digests of the native raw graph, exported graph, type records, accepted choices and receiver evidence. Recalculating trace membership requires the private observations.

### Earlier native controls

The [42 original runs](artifacts/v31/public/native_dev6.csv) and [safety and time counters](artifacts/v31/public/native_runs.csv) are retained for forensic comparison. They used the pre-fix type rule and default local CPU cutoff. Native adaptive static H had 707/2,421 production hits/exports, compared with 715/2,422 for DeepSeek choices and roles. Across all files the ordering reversed to 2,621/6,225 versus 2,616/6,212. Those differences are sensitive to deferred work. [Binding diagnosis](artifacts/v31/public/native_binding.csv) found that every one of the 65 observed but unpublished DeepSeek suggestions in that combined run required a receiver to match its signature. Those runs did not include the new receiver adapter.


## Milestone 4 · Checking normal returns and guarded dictionary lookups

A joint verifier checked 114 masked production bodies on six projects. After one correction pass, DeepSeek recovered **all 63 verified return and lookup facts** from a broader static search. Both methods established an outer type on five previously open, untyped returns. Both certified the same guarded lookup in PyJWT. Their difference is in how many loop-head facts they propose and retain.

| Candidate source | Candidates in this check | Verified | Loop-head | Return / lookup | New outer types |
|---|---:|---:|---:|---:|---:|
| Structural search | 900 | 102 | 39 | 63 | 5 |
| DeepSeek first pass | 72 | 65 | 5 | 60 | 5 |
| Retained plus one repair pass | 69 | 68 | 5 | 63 | 5 |

We ran the repair check on the 65 retained facts plus four new candidates. The first call set also had two truncations and one malformed proposal. Candidate count is a measure of verifier work, with no implication of lower end-to-end cost. The 121 model requests cost an estimated $0.02995. The control uses no tokens.

At `PyJWS.decode`, the exact `decode_complete` body always returns a fresh dictionary with `header`, `payload` and `signature` on normal return. The verifier can rule out a missing `payload` on that direct branch. The query stays open for a possible override. The corresponding `PyJWT.decode` does not pass. Only this one proof needs a second function. All other results were also provable individually. The original primitive sieve cannot express this contract. Structural enumeration found it as well.

[Initial experiment](artifacts/v31/public/contracts.csv) · [Repair](artifacts/v31/public/contract_repair.csv) · [Guarded query implementation](pythonstan/clients_and_eval/normal_contracts_v31.py) · [Proof obligations](artifacts/stage1_v3_1_blueprint.md)

The offline replay checks receipt consistency. To reconstruct all six source snapshots and re-run the 121 request digests and every proof without any model call or private trace, use a fresh checkout with Python 3.12 and PyYAML.

```sh
bash scripts/v31/get_sources.sh --all
python -m scripts.v31.replay_contracts --sources
```

The first command fetches pinned public GitHub revisions into `inputs/projects`. The second parses code without executing the packages. The native trace comparison requires the separate benchmark bundle.


## Milestone 3 · Entry-sensitive dispatch

The strongest static and DeepSeek configurations tied at **98.38% target-hop F1** on DynMicro-160. Both found 182/182 target calls, added six false positives and reached 97.83% whole-case F1. The measured audit found zero false silences in 488 matched functions and zero normal-exit flags in 546 checks. The result exceeds 96.2% but the required advantage over the strongest static arm has not been shown. There is no authorization by these results to expand the study.

| Treatment | TP | FP | FN | Target F1 |
|---|---:|---:|---:|---:|
| Static, all eligible candidates | 182 | 28 | 0 | 92.86% |
| Static, configuration matches only | 178 | 5 | 4 | 97.53% |
| Static, construction evidence plus reachable caller | 182 | 6 | 0 | 98.38% |
| DeepSeek, narrow context without settings | 179 | 24 | 3 | 92.99% |
| DeepSeek, narrow context with settings | 182 | 17 | 0 | 95.54% |
| DeepSeek, complete entry context | 182 | 8 | 0 | 97.85% |
| DeepSeek, complete entry with reasoning enabled | 182 | 6 | 0 | 98.38% |

The source-only opportunity rule produced 33 sites in 30 cases. All other cases retained the common finite-transfer result. [First trial](artifacts/v31/public/dynamic_dispatch.json) and [entry-context trial](artifacts/v31/public/entry_dispatch.json) include per-case scores and normalized choices. The stronger static control was developed during the same study. All 160 cases are development data. None of these results is evidence of unseen generalization.

### Replay

With Python 3.12 and PyYAML installed, run `bash scripts/replay_v3_1.sh`. This command uses the published native graphs and normalized receipts. It rebuilds the finite proofs, checks the masked requests, checks the heuristic admission gates and reproduces all 13 sets of 160 scores without API access. It does not rerun the provider. The native solver can be run separately with `PYTHONHASHSEED=0 python -m scripts.v31.micro_base`.

## Milestone 2 · Finite dispatch

The source-only transfer checks an isolated no-argument invocation over a bounded subset of Python. It either specializes project function edges for the scopes it proved, or returns the full original graph on refusal. The entry-specific view is separate from whole-project reachability. It uses the same strong static control for every trial and no model calls.

| DynMicro-160 | Target TP / FP / FN | Target F1 | Whole-case TP / FP / FN | Whole-case F1 |
|---|---|---:|---|---:|
| Reconstructed static H | 146 / 12 / 36 | 85.88% | 458 / 20 / 46 | 93.28% |
| H with finite transfer | 158 / 5 / 24 | 91.59% | 471 / 13 / 33 | 95.34% |

In the 24 loop cases the score rose from 15/4/10 to 25/0/0. All 90 whole-case edges in that group matched. The transfer proved 39 complete entries. The other 121 retained their prior graphs. All 39 proved entries matched the recorded whole-case graph with no negative verdict contradicting an observed function. This is a deterministic improvement available to all arms. [Proof traces and refusals](artifacts/v31/public/finite_4096.json) include the invoked scopes, writes and per-case scores. Run `PYTHONHASHSEED=0 python -m scripts.v31.finite_trials 64 96 128 130 131 4096` to repeat the six caps.

## Milestone 1 · Guarding unreachable verdicts and testing OpenSeed

The safety change downgrades unsupported negative verdicts to unknown. It leaves positive verdicts intact. Each before/after comparison uses the same solver state. [Per-project and per-case results](artifacts/v31/public/guard.csv) include the number of trace-matched functions.

| Workload | Matched executed functions | False silences before → after | All negative verdicts before → after |
|---|---:|---:|---:|
| DynMicro-160 | 488 | 7 → 0 | 122 → 64 |
| Dev-6 | 995 | 30 → 0 | 31 → 0 |

The six-project guard withdrew every negative. This is a safety improvement with a substantial cost in utility. The measured zero refers only to trace-matched functions. It cannot certify global soundness. [The original 37 locations](artifacts/v31/public/native_failures.csv) include implicit protocol calls and loop-driven dispatch.

### Source-guided selection

We locked 366 non-test call expressions across six projects using static information. The model chose at most one target per expression. We counted an observed match when its caller–callee pair was present in the trace and absent from Target-1B. Multiple expressions can share a pair. The trace does not establish which expression executed.

| Selector | Matches | Choices | Matches per choice | First-ranked misses recovered |
|---|---:|---:|---:|---:|
| Static Top-1 | 122 | 366 | 33.33% | 0/70 |
| DeepSeek Flash | 180 | 285 | 63.16% | 59/70 |

DeepSeek agreed with static Top-1 on 174/366 requests, including 84/236 with multiple candidates. One static hit was lost. The separate diagnostic panel was enriched for prior misses after freezing the candidate universe. It yielded 19/30 static, 26/30 canonical, 27/30 forward, 26/30 reversed and 27/30 without source lookups. The lookup did not show a benefit here. These numbers cannot certify the historical 30-ticket gate.

### Additive call-graph client

This client preserves all original exports. It skips suggestions at a line with any exact-tagged export from that caller. Such a line shield can suppress legitimate nested calls. The client adds only heuristic targets with unresolved dispatch. It does not rerun the fixed point. Production excludes test endpoints at either end. Trace coverage is incomplete, so observed share is a precision proxy.

| Client | Production hits / 1,412 | Production exports | Observed share | Unwitnessed | All-files hits / 5,009 | All-files exports |
|---|---:|---:|---:|---:|---:|---:|
| Target-1B | 656 | 2,230 | 29.42% | 1,574 | 2,455 | 5,878 |
| Static Top-1 | 752 | 2,477 | 30.36% | 1,725 | 2,551 | 6,125 |
| DeepSeek Flash | 773 | 2,436 | 31.73% | 1,663 | 2,572 | 6,084 |
| Full source menu | 827 | 3,244 | 25.49% | 2,417 | 2,626 | 6,892 |

[Selector results](artifacts/v31/public/selector.csv) · [Client results](artifacts/v31/public/open_overlay.csv) · [Research notebook](artifacts/RESEARCH_NOTEBOOK.md) · [Trust boundary](artifacts/TCB_DECOUPLING_LEDGER.md)

## Local verification

Run the receipt and frozen-file checks with Python 3.12. The first command uses the standard library and requires no credentials.

```sh
python -ISB scripts/v31/check_public.py
python -m pip install PyYAML==6.0.3 pytest==8.4.2 hypothesis z3-solver==5.4.1.0
python -m pytest -q tests/unit/untrusted_llm/test_investigate_v31.py tests/unit/untrusted_llm/test_policy_v3.py tests/unit/untrusted_llm/test_routed_seed_v2.py
PYTHONHASHSEED=0 python -m scripts.v31.reach micro
```

The standalone checker verifies the published counts against normalized local receipts. It does not authenticate a provider or regenerate private observations. The full macro and historical relay runners additionally require pinned source trees, the original trace bundle and the isolated research harness. Their placement is described in [the notebook](artifacts/RESEARCH_NOTEBOOK.md). This branch deliberately omits paid inference credentials, opaque caches, raw completions, trace bundles and third-party project trees. The original implementation notes are available in [README_S10.md](README_S10.md).
