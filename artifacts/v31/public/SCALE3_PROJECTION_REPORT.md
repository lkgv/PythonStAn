# Pyxis 3.1 · What the first repair changed

Guided analysis on production files went from **15 to 0** observed closed-type exclusions. It retained **3,037 of 3,204** previously closed predictions (94.79%). 13 previous errors and 154 previously clean predictions became open. The new total includes 47 newly closed coordinates.

Study A isolates changes to type publication on the nine development projects. The [registered results](SCALE3_PRIMARY_REPORT.md) remain the reference. Study A reran 66 treatments with their original inputs and cached decisions. [Independent recomputation](scale3_s6a_rescore.json) covered all 99 build and view combinations. There were no new model queries.

## What changed in the client

The type client checks how a value reached a slot before publishing a closed prediction. This includes exception handlers, zero-iteration paths, generator completion, cell bindings, imports performed inside functions, unresolved assignments and dynamic class creation. A new obligation propagates along the relevant dependencies. A possible normal fallthrough can add a concrete alternative. A still unknown writer can keep a result open even when it also has a known type.

Study A already withheld exclusive type publication for function-local imports lacking a stability guarantee across calls. This conservative client rule can cost coverage. It leaves solver facts in place. Neither this audit nor the subsequent verifier work adds a global exception for ordinary functions, imports or class attributes. The [patch](scale3_s6a.patch) applies the same structural checks to all projects.

The [type audit](SCALE3_TYPE_FORENSICS.md) gives the two accuracy denominators, the underlying production definitions and the test evidence for every discounted observation. The tables below retain the full trace, including test-harness substitutions.

## Coverage and observed safety

All arrows compare S2R with study A on the same inputs. The library build excludes tests. The production view filters the full build after solving. These views overlap. Counts across views must stay separate.

* **Kept** is the fraction of the original closed coordinates still closed, including those whose type set changed. A newly closed coordinate cannot compensate for a lost one in this percentage.
* **Exclusions** count observations missing from closed predictions after applying the registered identity check and the library ancestry rule. **External** counts exclusions resolved separately by that ancestry rule.
* **Open misses** count predictions with an open boundary and positive named members that do not cover every observation. They help track displaced uncertainty. **Dead** and **Silent** count contradicted normal-exit and negative reachability claims.

| Scope | Arm | Observed | Closed | Kept | Exclusions | External | Open misses | Dead | Silent |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Production | B | 23,412 | 3,062 → 2,937 | 94.45% | 14 → 0 | 0 → 0 | 2,027 → 2,068 | 0 | 0 |
| Production | P0 | 23,412 | 3,206 → 3,086 | 94.79% | 15 → 0 | 0 → 0 | 2,323 → 2,373 | 0 | 0 |
| Production | L | 23,412 | 3,204 → 3,084 | 94.79% | 15 → 0 | 0 → 0 | 2,297 → 2,337 | 0 | 0 |
| All files | B | 53,409 | 11,686 → 10,733 | 89.95% | 29 → 0 | 0 → 0 | 2,496 → 2,562 | 0 | 0 |
| All files | P0 | 53,409 | 11,876 → 10,928 | 90.13% | 30 → 0 | 0 → 0 | 2,864 → 2,940 | 0 | 0 |
| All files | L | 53,409 | 11,874 → 10,926 | 90.13% | 30 → 0 | 0 → 0 | 2,807 → 2,873 | 0 | 0 |
| Library | B | 23,412 | 3,041 → 2,928 | 94.80% | 12 → 0 | 0 → 0 | 1,704 → 1,732 | 0 | 0 |
| Library | P0 | 23,412 | 3,166 → 3,056 | 95.04% | 13 → 0 | 4 → 4 | 2,116 → 2,153 | 0 | 0 |
| Library | L | 23,412 | 3,164 → 3,054 | 95.04% | 13 → 0 | 4 → 4 | 2,061 → 2,092 | 0 | 0 |

In the full production view, observed closed-type exclusions are 0 under unassisted B, 0 under static P0 and 0 under guided L. The denominators are 23,412 observed slots, 4,912 checked normal exits and 5,179 checked executions under L. This evidence comes from passing traces. It cannot certify safety for unseen executions.

### Production files by project under L

![Survival of prior closed predictions on each of the nine projects](scale3_s6a_coverage.svg)

“Clean” means that a closed prediction had no observed exclusion, including before the ancestry adjustment. Widened here requires a strict superset at a coordinate that stayed closed. Removed means the old closed coordinate became absent.

| Project | Observed | Closed | Exclusions | Reopened errors | Reopened clean | Widened | Removed | Newly closed | Open misses |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 3,458 | 692 → 673 | 0 → 0 | 0 | 24 | 1 | 0 | 5 | 258 → 258 |
| Lektor | 3,827 | 509 → 477 | 2 → 0 | 2 | 42 | 11 | 0 | 12 | 342 → 346 |
| Celery | 10,429 | 1,282 → 1,232 | 13 → 0 | 11 | 62 | 21 | 0 | 23 | 1,212 → 1,241 |
| PyJWT | 473 | 68 → 68 | 0 → 0 | 0 | 0 | 2 | 0 | 0 | 54 → 55 |
| DiskCache | 1,449 | 170 → 169 | 0 → 0 | 0 | 2 | 5 | 0 | 1 | 139 → 143 |
| Arrow | 793 | 65 → 63 | 0 → 0 | 0 | 3 | 0 | 0 | 1 | 60 → 61 |
| WTForms | 978 | 149 → 146 | 0 → 0 | 0 | 3 | 5 | 0 | 0 | 77 → 77 |
| Furl | 467 | 65 → 65 | 0 → 0 | 0 | 1 | 0 | 0 | 1 | 47 → 47 |
| Mezzanine | 1,538 | 204 → 191 | 0 → 0 | 0 | 17 | 2 | 0 | 4 | 108 → 109 |

### Where did guided coverage decline?

Each group starts with all modules and then shows up to five modules losing the most previous closures. Full production and full tests are disjoint. The library is independent. Return, self or cls, and other slot names partition the losses by lexical spelling. The last column counts reopened predictions missing an observed type. Concentration within a module does not establish the cause.

| Tree | Module | Prior | Kept | Lost | New | Now | Return | self or cls | Other | Open misses |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Full · prod | All modules | 3,204 | 3,037 | 167 | 47 | 3,084 | 66 | 3 | 98 | 13 |
| Full · prod | `supervisor.options` | 128 | 111 | 17 | 3 | 114 | 1 | 0 | 16 | 0 |
| Full · prod | `celery.app.builtins` | 10 | 2 | 8 | 0 | 2 | 0 | 0 | 8 | 1 |
| Full · prod | `supervisor.http` | 38 | 32 | 6 | 0 | 32 | 0 | 0 | 6 | 0 |
| Full · prod | `lektor.cli` | 13 | 7 | 6 | 0 | 7 | 0 | 0 | 6 | 2 |
| Full · prod | `lektor.db` | 56 | 50 | 6 | 1 | 51 | 6 | 0 | 0 | 0 |
| Full · tests | All modules | 8,670 | 7,665 | 1,005 | 177 | 7,842 | 81 | 4 | 920 | 13 |
| Full · tests | `supervisor.tests.test_rpcinterfaces` | 342 | 196 | 146 | 5 | 201 | 4 | 0 | 142 | 0 |
| Full · tests | `supervisor.tests.test_process` | 345 | 201 | 144 | 36 | 237 | 4 | 0 | 140 | 0 |
| Full · tests | `supervisor.tests.test_options` | 387 | 274 | 113 | 14 | 288 | 10 | 0 | 103 | 0 |
| Full · tests | `supervisor.tests.test_dispatchers` | 213 | 135 | 78 | 11 | 146 | 4 | 0 | 74 | 0 |
| Full · tests | `supervisor.tests.test_events` | 130 | 68 | 62 | 3 | 71 | 0 | 0 | 62 | 0 |
| Library | All modules | 3,164 | 3,007 | 157 | 47 | 3,054 | 67 | 1 | 89 | 11 |
| Library | `supervisor.options` | 128 | 111 | 17 | 3 | 114 | 1 | 0 | 16 | 0 |
| Library | `celery.app.builtins` | 10 | 2 | 8 | 0 | 2 | 0 | 0 | 8 | 1 |
| Library | `supervisor.http` | 38 | 32 | 6 | 0 | 32 | 0 | 0 | 6 | 0 |
| Library | `lektor.cli` | 13 | 7 | 6 | 0 | 7 | 0 | 0 | 6 | 2 |
| Library | `lektor.db` | 56 | 50 | 6 | 1 | 51 | 6 | 0 | 0 | 0 |

[All module totals](scale3_s6a_module_coverage.csv) · [Module ranges and slot classes](scale3_coordinate_strata.json)

## Did the client widen predictions or withdraw them?

The first table holds the set of coordinates fixed to the intersection. “Other” is a set replacement that is neither contained nor containing. Members count the named types in that intersection. Single counts the single-member predictions over **all** closed coordinates in each run.

| Scope | Arm | Kept | Equal | Wider | Narrower | Other | Members S2R | Members A | Single S2R | Single A |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Production | B | 2892 | 2847 | 45 | 0 | 0 | 2921 | 2966 | 3033 | 2864 |
| Production | P0 | 3039 | 2992 | 47 | 0 | 0 | 3078 | 3125 | 3168 | 3002 |
| Production | L | 3037 | 2990 | 47 | 0 | 0 | 3073 | 3120 | 3168 | 3002 |
| All files | B | 10511 | 10453 | 58 | 0 | 0 | 10559 | 10617 | 11641 | 10635 |
| All files | P0 | 10704 | 10644 | 60 | 0 | 0 | 10766 | 10826 | 11821 | 10818 |
| All files | L | 10702 | 10642 | 60 | 0 | 0 | 10761 | 10821 | 11821 | 10818 |
| Library | B | 2883 | 2838 | 45 | 0 | 0 | 2911 | 2956 | 3013 | 2856 |
| Library | P0 | 3009 | 2962 | 47 | 0 | 0 | 3039 | 3086 | 3136 | 2980 |
| Library | L | 3007 | 2960 | 47 | 0 | 0 | 3034 | 3081 | 3136 | 2980 |

The second table follows just the coordinates that were closed and became open. Error, External and Clean partition their original status. Equal, Wider and Lost any partition the relation between the positive member sets. The last two columns check whether those members still cover the observed types. Neither outcome restores a proof of closure.

| Scope | Arm | Reopened | Error | External | Clean | Equal | Wider | Lost any | Cover seen | Miss seen |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Production | B | 170 | 13 | 0 | 157 | 158 | 12 | 0 | 157 | 13 |
| Production | P0 | 167 | 13 | 0 | 154 | 154 | 13 | 0 | 154 | 13 |
| Production | L | 167 | 13 | 0 | 154 | 154 | 13 | 0 | 154 | 13 |
| All files | B | 1175 | 26 | 0 | 1149 | 1160 | 15 | 0 | 1149 | 26 |
| All files | P0 | 1172 | 26 | 0 | 1146 | 1156 | 16 | 0 | 1146 | 26 |
| All files | L | 1172 | 26 | 0 | 1146 | 1156 | 16 | 0 | 1146 | 26 |
| Library | B | 158 | 11 | 0 | 147 | 148 | 10 | 0 | 147 | 11 |
| Library | P0 | 157 | 11 | 0 | 146 | 147 | 10 | 0 | 146 | 11 |
| Library | L | 157 | 11 | 0 | 146 | 147 | 10 | 0 | 146 | 11 |

[Full state transition tables](scale3_s6a_width.csv) · [Type predictions, observed identities and outcomes at exceptions](scale3_s6a_type_incidents.csv)

## Every L counterexample

A row appears if the guided arm has a residual type exclusion in either study. The two numbers are the old and new positive set sizes. **Covered** means the coordinate stayed closed and now covers the observation. **Open** and **absent** withdraw the old claim. **External** applies the registered library ancestry rule. A dash indicates no residual in either arm of that comparison, or no library coordinate for a test. The CSV gives the separate missed sets for each build, arm and study.

| File | Scope | Slot | Missed type | Full | Library |
|---|---:|---:|---:|---:|---:|
| Prod | `lektor.cli.build_cmd.<locals>._build` | `Builder` | `unittest.mock.MagicMock` | open 1→1 | open 1→1 |
| Prod | `lektor.cli.deploy_cmd` | `publish` | `unittest.mock.MagicMock` | open 1→1 | open 1→1 |
| Test | `tests.admin.test_api.test_eventstream_yield_bytes.<locals>.testfunc` | `<return>` | `NoneType` | covered 2→3 | — |
| Prod | `celery.app.base.Celery.setup_security` | `setup_security` | `unittest.mock.MagicMock` | open 1→1 | open 1→1 |
| Prod | `celery.app.builtins.add_group_task.<locals>.group` | `maybe_signature` | `unittest.mock.MagicMock` | open 1→1 | open 1→1 |
| Prod | `celery.app.trace.build_tracer` | `task_after_return` | `unittest.mock.Mock` | open 1→1 | open 1→1 |
| Prod | `celery.app.trace.build_tracer` | `task_before_start` | `unittest.mock.Mock` | open 1→1 | open 1→1 |
| Prod | `celery.app.trace.build_tracer` | `task_on_success` | `unittest.mock.Mock` | open 1→1 | open 1→1 |
| Prod | `celery.app.trace.build_tracer.<locals>.trace_task` | `signature` | `unittest.mock.MagicMock` | — | open 1→1 |
| Prod | `celery.app.utils.bugreport` | `celery` | `.celery` | open 1→1 | open 1→1 |
| Prod | `celery.app.utils.detect_settings` | `info` | `celery.app.utils.settings_info_t` | open 1→1 | open 1→1 |
| Prod | `celery.canvas._chain.prepare_steps` | `use_link` | `NoneType` | open 1→1 | — |
| Prod | `celery.canvas._chain.run` | `use_link` | `NoneType` | open 1→1 | — |
| Prod | `celery.concurrency.gevent.Timer.__init__` | `_Greenlet` | `unittest.mock.Mock` | open 1→1 | open 1→1 |
| Prod | `celery.events.state.State._create_dispatcher.<locals>._event` | `<return>` | `NoneType` | covered 1→2 | covered 1→2 |
| Prod | `celery.platforms.Pidfile.read_pid` | `<return>` | `NoneType` | covered 1→2 | covered 1→2 |
| Prod | `celery.worker.control.registered.<locals>._extract_info` | `taskinfoitems` | `builtins.list` | open 1→1 | — |
| Test | `t.unit.concurrency.test_prefork.test_AsynPool.test_gen_not_started.<locals>.gen` | `<return>` | `NoneType` | covered 1→2 | — |
| Test | `t.unit.utils.test_local.test_celery_import.test_import_celery` | `celery` | `.celery` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_Blueprint.test_apply` | `A` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_Blueprint.test_apply` | `D` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with` | `b1s1` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with` | `b1s2` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with` | `b2s1` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with` | `b2s2` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_Blueprint.test_steps_added_to_unclaimed` | `xxA` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_Blueprint.test_topsort_raises_KeyError` | `Step` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_ConsumerStep.test_start_no_consumers` | `Step` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_ConsumerStep.test_start_stop_shutdown` | `Step` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_Step.test_blueprint_name` | `X` | `celery.bootsteps.StepType` | open 1→1 | — |
| Test | `t.unit.worker.test_bootsteps.test_Step.test_blueprint_name` | `Y` | `celery.bootsteps.StepType` | open 1→1 | — |

## What happened to the call graph?

B uses the unassisted solver. P0 and L are the static and model-guided policies. On the large panel, NoV disables verification and −V keeps deterministic verification only. Hits count ordinary observed exports. Joint requires exact support in both native storage and export. Linked counts observed joint hits with a proof link. Mono counts monomorphic sites.

| Panel | Scope | Arm | Closed | Exclusions | Hits | Joint | Linked | Mono |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Dev6 | Production | B | 675 → 655 | 0 → 0 | 715 → 715 | 641 → 641 | 0 → 0 | 1,786 → 1,786 |
| Dev6 | Production | P0 | 721 → 702 | 0 → 0 | 944 → 944 | 720 → 720 | 0 → 0 | 1,769 → 1,769 |
| Dev6 | Production | L | 721 → 702 | 0 → 0 | 995 → 995 | 730 → 730 | 9 → 9 | 1,770 → 1,770 |
| Dev6 | Library | B | 672 → 652 | 0 → 0 | 627 → 627 | 570 → 570 | 0 → 0 | 1,788 → 1,788 |
| Dev6 | Library | P0 | 722 → 703 | 0 → 0 | 852 → 852 | 575 → 575 | 0 → 0 | 1,769 → 1,769 |
| Dev6 | Library | L | 722 → 703 | 0 → 0 | 906 → 906 | 575 → 575 | 0 → 0 | 1,770 → 1,770 |
| Scale3 | Production | B | 2,387 → 2,282 | 14 → 0 | 2,518 → 2,518 | 2,402 → 2,402 | 0 → 0 | 4,631 → 4,631 |
| Scale3 | Production | P0 | 2,485 → 2,384 | 15 → 0 | 2,898 → 2,898 | 2,380 → 2,380 | 0 → 0 | 4,523 → 4,523 |
| Scale3 | Production | L | 2,483 → 2,382 | 15 → 0 | 3,034 → 3,034 | 2,380 → 2,380 | 0 → 0 | 4,528 → 4,528 |
| Scale3 | Production | -V | 2,483 → 2,382 | 15 → 0 | 3,034 → 3,034 | 2,380 → 2,380 | 0 → 0 | 4,528 → 4,528 |
| Scale3 | Production | NoV | 2,416 → 2,313 | 14 → 0 | 3,034 → 3,034 | 2,380 → 2,380 | 0 → 0 | 4,526 → 4,526 |
| Scale3 | Library | B | 2,369 → 2,276 | 12 → 0 | 2,329 → 2,329 | 2,215 → 2,215 | 0 → 0 | 4,460 → 4,460 |
| Scale3 | Library | P0 | 2,444 → 2,353 | 13 → 0 | 2,682 → 2,682 | 2,200 → 2,200 | 0 → 0 | 4,352 → 4,352 |
| Scale3 | Library | L | 2,442 → 2,351 | 13 → 0 | 2,810 → 2,810 | 2,200 → 2,200 | 0 → 0 | 4,352 → 4,352 |
| Scale3 | Library | -V | 2,442 → 2,351 | 13 → 0 | 2,810 → 2,810 | 2,200 → 2,200 | 0 → 0 | 4,352 → 4,352 |
| Scale3 | Library | NoV | 2,380 → 2,287 | 12 → 0 | 2,810 → 2,810 | 2,200 → 2,200 | 0 → 0 | 4,350 → 4,350 |

### Counts of runs with different recorded digests or sequences

Every comparison fixes project, build, arm, observations and K. Visits and interpreted count unequal sequences, including repeated evaluations. Other columns compare the stored digests. The table uses one row per solve even where two views were scored. It can reveal unintended changes to the graph or selection independently of the accuracy metrics.

| Arm | Runs | Roles | Queries | Seeds | Visits | Interpreted | Attempts | Accepts | Raw | Export | Types |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| B | 18 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 18 |
| P0 | 18 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 18 |
| L | 18 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 18 |
| NoV | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 6 |
| -V | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 6 |

[Per-arm deltas and identities](scale3_s6a_deltas.csv) · [Paired policy changes](scale3_s6a_paired.csv) · [All 99 views](scale3_s6a_views.csv) · [Group totals](scale3_s6a_summary.csv)

## Measurement and costs

The matched sums are process CPU seconds. Export covers the interval after solver completion through client export. “All” covers processing through the end of the treatment. It includes validation and other work inside the timer. Shared hardware and overlapping runs limit runtime inference.

| Arm | Runs | Solver S2R | Solver A | Export S2R | Export A | All S2R | All A |
|---|---:|---:|---:|---:|---:|---:|---:|
| B | 18 | 1,571.8 | 1,194.8 | 317.9 | 261.7 | 2,886.9 | 2,226.4 |
| P0 | 18 | 3,858.5 | 3,080.4 | 472.2 | 365.0 | 5,384.6 | 4,343.0 |
| L | 18 | 3,924.1 | 3,121.6 | 463.6 | 360.8 | 5,454.8 | 4,335.2 |
| NoV | 6 | 2,078.5 | 1,847.2 | 280.0 | 234.2 | 3,021.3 | 2,679.6 |
| -V | 6 | 2,240.6 | 1,932.7 | 287.1 | 256.3 | 3,229.5 | 2,787.8 |

Study A used **3.105 solver CPU hours**, 3.515 through export and 4.548 through treatment completion. The successful OS processes used 4.731 CPU hours including interpreter overhead. Their median wall time was 1248.9 s and their maximum was 9551.0 s. Peak per-process resident memory was 1338.2 MiB.

On the first launch two library baselines reached a measurement assertion. PyJWT and WTForms exposed an openness reason the original logger did not recognize. The other 16 processes were interrupted. None of those attempts supplied a score. The [separately recorded adapter](scale3_s6a_measurement.json) recognizes the new obligation and still checks every measured record against the actual client. The [process ledger](scale3_s6a_clocks.csv) charges all 18 unsuccessful processes separately at 210.679 CPU seconds.

## Reproduction and status

* [Design and source digests](scale3_s6a_design.json) · [Protocol](SCALE3_FOLLOWUP_PROTOCOL.md) · [New projection code and tests](scale3_s6a.patch)
* The isolated tree passed **5640 passed, 2 skipped in 1733.85s (0:28:53)**. The boundary result was **PASSED: 637 file(s) passed TCB boundary audit.**.
* The reconstructed source digest is `36afd4294147c377e4cac143077c2841e95f901bd815580345a642ef4e0c8f85`. The release preserves the original engine. Apply the cumulative patch in a separate checkout to inspect study A. No patch is required to run the [public replay](../../../scripts/replay_v3_1.sh).
* [Verifier costs](scale3_s6a_property_costs.csv) · [Nomination outcomes](scale3_s6a_nomination_checks.csv) · [Host state snapshots](scale3_s6a_hosts.csv) · [Observation CPU](scale3_s6a_host_cpu.csv)

Study B adds two-hop eligibility checks to this projection and repeats all 286 treatment choices. The [Scan extension](SCALE3_SCAN_EXTENSION.md) adds Dev-6 comparison arms. A separately approved [Study C](SCALE3_STUDY_C_PROTOCOL.md) tests non-closing dispatch. This projection checkpoint alone does not authorize opening the remaining 48 projects.
