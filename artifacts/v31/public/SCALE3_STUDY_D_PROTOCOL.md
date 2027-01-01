# Study D · One bounded offline recovery experiment

## Decision before running

The original Study C treatment has completed all nine guided projects in both builds. The [three full-build receipts](scale3_c_quorum.json) establish a necessary condition for the separately authorized recovery study. Other C arms and the two live-proposal replays can finish in parallel. Their published results will remain separate.

| Original cached C | Matched requests | Reached | Refused only | Never reached | Directed checks on matches | Verified | Linked |
|---|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 33 | 33 | 33 | 0 | 66 | 0 | 0 |
| Lektor | 61 | 50 | 50 | 11 | 100 | 0 | 0 |
| Celery | 90 | 77 | 77 | 13 | 154 | 0 | 0 |
| Scale-3 | 184 | 160 | 160 | 24 | 320 | 0 | 0 |

A request matches if at least one nominated target appears among the witnessed expression targets. It counts once even across repeat checks. The refusal fraction among reached matches is 100%. The [C protocol](SCALE3_STUDY_C_PROTOCOL.md) permits at most 50%. No pending control can change that result. These records commit to the per-request states, input data, search logs and scored receipts. Replay the complete check after C release with `python -m scripts.s3.trial_trigger`.

The [pair audit](SCALE3_PAIR_OPPORTUNITIES.md) identified 100 missing observed exports among the 104 in-menu opportunities selected by the dialogue procedure, relative to the original S2R deterministic verifier. Those are hypotheses. They supply **no** proof credit here. In particular a real call path to the owner may be absent, independently of whether a reviewer picked a correct method name.

### What can actually be recovered

I repeated the [opportunity audit](scale3_d_preflight.json) against the **C cached** full-build production exports. At the 1,070 candidate expressions, 121 distinct witnessed project–caller–callee pairs remain absent. Only 104 appear in the offered menus. All 17 out-of-menu pairs are in Celery. The table counts each missing pair at most once per project, even if several expressions or candidates name it.

| Project | Missing | In menu | Bind1 | S3 cached | First | Dialogue |
|---|---:|---:|---:|---:|---:|---:|
| Supervisor | 9 | 9 | 7 | 9 | 9 | 9 |
| Lektor | 19 | 19 | 11 | 14 | 16 | 18 |
| Celery | 83 | 66 | 30 | 61 | 50 | 63 |
| DiskCache | 4 | 4 | 2 | 1 | 4 | 4 |
| Arrow | 1 | 1 | 0 | 1 | 1 | 1 |
| WTForms | 4 | 4 | 3 | 4 | 4 | 4 |
| Furl | 1 | 1 | 1 | 1 | 1 | 1 |
| PyJWT and Mezzanine | 0 | 0 | 0 | 0 | 0 | 0 |
| **All nine** | **121** | **104** | **54** | **91** | **85** | **100** |

The 160 reached, witnessed **requests** on Scale-3 use a different denominator. In C's settled native projection, 63 had neither an exact incoming edge to the enclosing callable nor a matching exact target at the statement. Another 39 had an incoming edge alone, 15 had a matching target alone and 43 had both. Thus 78 lacked an exact incoming edge, and 58 already had a matching exact method at the site. These facts can overlap. The existence of a raw edge alone says nothing about whether its source frame is usable or whether an export survives. This retrospective partition motivates looking for real entries and tracing publication separately.

## Design

One offline experiment, 72 newly registered solves, one immutable solver image and **zero additional inference calls**. Keep the six development projects and the three scale projects, the original builds, masks, observations, proposal journals, K = 200 and scoring rules. The other 48 projects remain sealed. No analysis, prompts, downloads, inspection or scoring of any of them. No tuning on microbenchmarks. No further solver revision or post-result selection of an arm in this experiment.

| Condition | Direction source | Full | Library | Role |
|---|---|---:|---:|---|
| D cached L | Original S3 property requests | 9 | 9 | Primary test of engine recovery |
| D Scan | Enumerate the same extension without requested targets | 9 | 9 | Search and cost control |
| D omit | Omit property requests, retain the 382 other contract decisions | 9 | 0 | Property isolation |
| D Bind1 | First statically bindable candidate per menu | 9 | 0 | Static targeting control |
| D dialogue | Previously sealed feedback votes and singleton carry | 9 | 9 | Secondary targeting test |

The [four locks](scale3_s6d_design.json) split these cells into [cached plus Scan](scale3_s6d_trial.json), [omit](scale3_s6dn_trial.json), [Bind1](scale3_s6dr_trial.json) and [dialogue](scale3_s6df_trial.json). Reuse byte-identical C baseline B files for scoring. The ordinary deterministic pass, NoV, −V, P0, local scheduling, role and seed inputs, quota, budget accounting, frame quarantine, revocation checks and client scoring remain unchanged. Use the original C controls once. Do not count them as fresh solves. Compare D cached against C cached to isolate the engine, D cached against D omit for marginal property value, and D dialogue against D Bind1, D omit, D cached and D Scan for targeting. Also compare the C first and dialogue proposals against C cached with the engine held fixed. The larger-output diagnostic reruns are excluded from all solver arms. Count every abstention. Preserve failed launches.

## What changes

The [cumulative patch](scale3_s6d.patch) reconstructs D from the registered S2R image. D changes four existing solver files relative to C. The option enables demand search. The property-call gate starts the search, the fixpoint pass can resubmit a fully rechecked positive candidate once, and native storage enforces descriptor-specific binding and records retractions. A fifth change updates an independent measurement assertion to check static and class binding. D adds 19 demand helpers and 18 test files. The original C engine remains sealed. The D runner freezes the C runner's protocol table using a read-only mapping. A separate observer records per-site refusal locations, the positions of the actual bound targets inside each offer and CPU spent recording these events. It leaves solver inputs and return values untouched. The exact reversible transformation and hashes are checked independently. The earlier runner remains available verbatim.

1. The primary verifier gets its existing deterministic attempt. A requested or enumerated extension runs only after refusal. For a rejected syntactic shape the optional extension can reconstruct the signed chain of actual IR temporaries, source positions and straight normal CFG path. Argument loads, stores and compiler dispatch cannot be silently skipped. Charge this as extension work.
2. Search backward from an ungrounded requested host by **one** explicit two-load predecessor call. Inspect up to two predecessor sites per missing host per sweep with up to four signed host goals per site. Never create an advisor vote. Each predecessor needs its own live incoming binding and complete proof. A later propagation step must independently establish the dependent caller. Do not spend a second extension attempt at an already requested site. The static Scan arm already searches those sites. Count predecessor attempts as directed work, including refusals.
3. Inspect at most 12 real calling sites, at most 12 relevant receiver alternatives and at most four selected routes per search. Check call operands, signed source identity, the appropriate frame version and actual invocation. Explicit unbound method arguments and local carriers need independent binding. For an initializer, inspect at most four constructor sites per entry lookup. An unused constructor result needs a real class call, an initializer call at that same statement and the same allocated instance at entry. Never turn a lexical class, synthetic root, trace label or suggested name into an allocation. Reject mixed frames and speculative proof inputs.
4. For each selected route check up to nine bounded producer families with up to four candidate instances per family. These cover direct members, getter and field relays, correlated operands, delegation, literal registries, module constants, a single constructor-returning helper, short local copies and composition through at most two explicit base initializer calls in C3 order. A getter-only property can exclude ordinary instance writes from class replacement only after checking at most 32 stores and at most eight local origins per relevant assignment. Unknown class aliases still veto. The private field needs independent integrity. A direct static method binds no receiver and a direct class method binds the declared class. Both need a signed descriptor and a compatible native call. Retain key, MRO, alias, reflective mutation, descriptor, signature, strong-reference and arity checks. Refuse unknown keyword packs. Candidate order can guide search only. Fully resolve the method and run the native binder independently of the direction.
5. Admit at most one additional positive witness at a site per visit. Keep both the producer and the call target open. Track frame prerequisites and input snapshots for revocation. Give no monomorphism, closure or negative credit to a positive-only witness. Distinguish search successes, actual writes, surviving linked uses, and newly recovered observed caller–callee pairs. Do not count another proof of an existing pair as new recall.

6. If an open candidate is installed and immediately revoked during propagation, let the ordinary proof search propose the identical target, route and transfer once more in that pass. Require strictly growing exact argument support with identical ports, no heuristic inputs and every other input unchanged. Run current-snapshot, frame, arity and commitment checks again. No stale certificate is reused. A retraction and a fresh submission are separate events in the cost record.

## Evaluation and stopping rule

Use original distinct observed pairs per project. Keep full-production, full-all-files and library-production views separate. Measure both raw traces and the independently adjudicated real-runtime stratum, count dead exits and false silences, show coverage and cost, and charge every inner search and rejected check. Compare both proposal counts and engine work. Lead with the net number of new observed exports. Report gross gains and losses, surviving link attribution, recall, Joint and observed share. Join approval positions to canonical, request-salted member IDs only after solving. For offers containing multiple members give a matched verification credit only to the actual bound target. Count a successful unrelated target separately. Keep predecessor checks separate from direct requests. Report observer CPU as a subset of extension time. No timer is deducted from the primary result. A single CPU observation is descriptive. Unobserved exports have unknown truth. A matched nomination that was never visited remains visible. For every changed ballot report its own matched denominator independently from the fixed 184-request original audit.

Keep all numerical thresholds from the C protocol and the original safety and scheduler requirements. Use **D cached L**, the same original matched census, D Scan and the unchanged controls for the primary decision. Require at least seven additional observed exports and seven additional Joint pairs over −V in full-production All-9, both net measures positive on Scale-3 with surviving two-hop attribution, at most 50% refusal-only among reached Scale-3 matches, and at least 20% fewer total attempts than Scan with equal or better observed and Joint counts. Also require L above P0 on recall and witnessed share on all three production panels, no real closed errors, dead exits or false silences on supported policies, both collapsed controls separated, and registered tight-budget or quarantine gains. Show safety of all supplemental treatments. Do not promote a failed primary result using a better-looking secondary contrast.

Only a complete passing decision permits the locked one-shot generalization evaluation. Otherwise keep all 48 projects untouched and preserve the negative result. The first C live budget, the 32,768-token amendment and the feedback charges are already reflected in the [dialogue ledger](SCALE3_C_DIALOGUE_RESULTS.md). This study makes no API calls and has no inference allowance.
