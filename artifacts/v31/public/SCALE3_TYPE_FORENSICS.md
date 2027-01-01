# Study A · Closed-type forensic audit

**On production files, guided real-runtime errors changed from 11 to 0.** Including test replacements, the count changed from 15 to 0. The number of closed predictions changed from 3,204 to 3,084. The [coverage report](SCALE3_PROJECTION_REPORT.md) measures how many clean predictions were lost and how many new ones appeared.

## What counts as an error

The unit is a closed coordinate (module, lexical scope, variable or return) with observed values. A coordinate fails if even one observed concrete type is missing. Accuracy counts passing coordinates divided by evaluated closed coordinates. It says nothing about unobserved inputs. Coverage, open misses, absent coordinates and dead exits are separate outcomes.

1. **Before ID** retains mismatches before runtime identity resolution. **After ID** is the stored `closed_violations` count. The registered library-only rule then checks recorded external subclass ancestry against a predicted parent. This check applies to both strata. The original count stays visible.
2. **Raw Trace incl. `unittest.mock` injections** keeps every witnessed type, including temporary test replacements. Raw errors are the registered residual after identity and ancestry checks.
3. **Real Runtime Types** removes only the specific injected type at an independently documented patched symbol. If other values were observed, the coordinate stays in the denominator. A mock-only coordinate leaves the denominator, even if its prediction happened to cover the mock. Unresolved cases, mock-valued callbacks and the stubbed dependency remain in this conservative stratum.

This is an observation-side sensitivity analysis. The two scores use the same solver output. No model calls, trace collection or reruns are needed to change the scoring stratum. Study A had already introduced a client obligation for function-local imports. It can lose precision even where tests make no changes. The solver has no blanket rule opening ordinary functions, imports or class members for these exceptions.

## Every Study A view

| View | Arms × projects | Before ID | After ID | Ancestry | Raw errors | Real errors | False silences | Dead exits |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Production | 33 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Library | 33 | 8 | 8 | 8 | 0 | 0 | 0 | 0 |
| All files | 33 | 12 | 0 | 0 | 0 | 0 | 0 | 0 |

Rows here count arm and project combinations. The views overlap, and repeated appearances of the same coordinate across arms do not represent independent failures. The [flag ledger](scale3_s6a_flag_details.csv) preserves every pre-identity flag, identity witness, residual and ancestry decision. It includes ordinary matches with a recorded mock so the denominator is checkable.

### Cases left after identity checking

| Coordinate | Resolution | Witness | Build and arm |
|---|---:|---:|---:|
| `jwt.api_jwt.PyJWT._validate_aud.self` | external subclass | `tests.test_compressed_jwt.CompressedPyJWT → jwt.api_jwt.PyJWT → builtins.object` | library L, library P0 |
| `jwt.api_jwt.PyJWT._validate_claims.self` | external subclass | `tests.test_compressed_jwt.CompressedPyJWT → jwt.api_jwt.PyJWT → builtins.object` | library L, library P0 |
| `jwt.api_jwt.PyJWT._validate_iss.self` | external subclass | `tests.test_compressed_jwt.CompressedPyJWT → jwt.api_jwt.PyJWT → builtins.object` | library L, library P0 |
| `jwt.api_jwt.PyJWT._validate_required_claims.self` | external subclass | `tests.test_compressed_jwt.CompressedPyJWT → jwt.api_jwt.PyJWT → builtins.object` | library L, library P0 |

## All nine projects

The reference uses exactly Study A’s matched arms. B means unassisted analysis, P0 means static selection and L means cached model guidance. Production is scored after solving the full build. Library excludes test files during the solve. All files includes tests during solving and scoring. Patches counts coordinates whose last missing type was a verified injection.

| View | Arm | Run | Before ID | After ID | Ancestry | Raw errors | Patches | Real errors | Real runtime | Raw trace |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Production | B | Reference | 19 | 14 | 0 | 14 | 4 | 10 | 3,050/3,060 (99.673%) | 3,048/3,062 (99.543%) |
| Production | B | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,937/2,937 (100.000%) | 2,937/2,937 (100.000%) |
| Production | P0 | Reference | 20 | 15 | 0 | 15 | 4 | 11 | 3,193/3,204 (99.657%) | 3,191/3,206 (99.532%) |
| Production | P0 | A | 0 | 0 | 0 | 0 | 0 | 0 | 3,086/3,086 (100.000%) | 3,086/3,086 (100.000%) |
| Production | L | Reference | 20 | 15 | 0 | 15 | 4 | 11 | 3,191/3,202 (99.656%) | 3,189/3,204 (99.532%) |
| Production | L | A | 0 | 0 | 0 | 0 | 0 | 0 | 3,084/3,084 (100.000%) | 3,084/3,084 (100.000%) |
| Library | B | Reference | 17 | 12 | 0 | 12 | 5 | 7 | 3,032/3,039 (99.770%) | 3,029/3,041 (99.605%) |
| Library | B | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,928/2,928 (100.000%) | 2,928/2,928 (100.000%) |
| Library | P0 | Reference | 22 | 17 | 4 | 13 | 5 | 8 | 3,156/3,164 (99.747%) | 3,153/3,166 (99.589%) |
| Library | P0 | A | 4 | 4 | 4 | 0 | 0 | 0 | 3,056/3,056 (100.000%) | 3,056/3,056 (100.000%) |
| Library | L | Reference | 22 | 17 | 4 | 13 | 5 | 8 | 3,154/3,162 (99.747%) | 3,151/3,164 (99.589%) |
| Library | L | A | 4 | 4 | 4 | 0 | 0 | 0 | 3,054/3,054 (100.000%) | 3,054/3,054 (100.000%) |
| All files | B | Reference | 138 | 29 | 0 | 29 | 4 | 25 | 11,659/11,684 (99.786%) | 11,657/11,686 (99.752%) |
| All files | B | A | 0 | 0 | 0 | 0 | 0 | 0 | 10,733/10,733 (100.000%) | 10,733/10,733 (100.000%) |
| All files | P0 | Reference | 142 | 30 | 0 | 30 | 4 | 26 | 11,848/11,874 (99.781%) | 11,846/11,876 (99.747%) |
| All files | P0 | A | 3 | 0 | 0 | 0 | 0 | 0 | 10,928/10,928 (100.000%) | 10,928/10,928 (100.000%) |
| All files | L | Reference | 142 | 30 | 0 | 30 | 4 | 26 | 11,846/11,872 (99.781%) | 11,844/11,874 (99.747%) |
| All files | L | A | 3 | 0 | 0 | 0 | 0 | 0 | 10,926/10,926 (100.000%) | 10,926/10,926 (100.000%) |

## Scale-3 detail

NoV disables the verifier. The −V arm enables its deterministic stage. P0 and L use different schedules and selections, so they cannot isolate the effect of verification on their own.

| View | Arm | Run | Before ID | After ID | Ancestry | Raw errors | Patches | Real errors | Real runtime | Raw trace |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Production | B | Reference | 14 | 14 | 0 | 14 | 4 | 10 | 2,375/2,385 (99.581%) | 2,373/2,387 (99.413%) |
| Production | B | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,282/2,282 (100.000%) | 2,282/2,282 (100.000%) |
| Production | P0 | Reference | 15 | 15 | 0 | 15 | 4 | 11 | 2,472/2,483 (99.557%) | 2,470/2,485 (99.396%) |
| Production | P0 | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,384/2,384 (100.000%) | 2,384/2,384 (100.000%) |
| Production | NoV | Reference | 14 | 14 | 0 | 14 | 4 | 10 | 2,404/2,414 (99.586%) | 2,402/2,416 (99.421%) |
| Production | NoV | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,313/2,313 (100.000%) | 2,313/2,313 (100.000%) |
| Production | -V | Reference | 15 | 15 | 0 | 15 | 4 | 11 | 2,470/2,481 (99.557%) | 2,468/2,483 (99.396%) |
| Production | -V | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,382/2,382 (100.000%) | 2,382/2,382 (100.000%) |
| Production | L | Reference | 15 | 15 | 0 | 15 | 4 | 11 | 2,470/2,481 (99.557%) | 2,468/2,483 (99.396%) |
| Production | L | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,382/2,382 (100.000%) | 2,382/2,382 (100.000%) |
| Library | B | Reference | 12 | 12 | 0 | 12 | 5 | 7 | 2,360/2,367 (99.704%) | 2,357/2,369 (99.493%) |
| Library | B | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,276/2,276 (100.000%) | 2,276/2,276 (100.000%) |
| Library | P0 | Reference | 13 | 13 | 0 | 13 | 5 | 8 | 2,434/2,442 (99.672%) | 2,431/2,444 (99.468%) |
| Library | P0 | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,353/2,353 (100.000%) | 2,353/2,353 (100.000%) |
| Library | NoV | Reference | 12 | 12 | 0 | 12 | 5 | 7 | 2,371/2,378 (99.706%) | 2,368/2,380 (99.496%) |
| Library | NoV | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,287/2,287 (100.000%) | 2,287/2,287 (100.000%) |
| Library | -V | Reference | 13 | 13 | 0 | 13 | 5 | 8 | 2,432/2,440 (99.672%) | 2,429/2,442 (99.468%) |
| Library | -V | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,351/2,351 (100.000%) | 2,351/2,351 (100.000%) |
| Library | L | Reference | 13 | 13 | 0 | 13 | 5 | 8 | 2,432/2,440 (99.672%) | 2,429/2,442 (99.468%) |
| Library | L | A | 0 | 0 | 0 | 0 | 0 | 0 | 2,351/2,351 (100.000%) | 2,351/2,351 (100.000%) |
| All files | B | Reference | 97 | 29 | 0 | 29 | 4 | 25 | 8,905/8,930 (99.720%) | 8,903/8,932 (99.675%) |
| All files | B | A | 0 | 0 | 0 | 0 | 0 | 0 | 8,041/8,041 (100.000%) | 8,041/8,041 (100.000%) |
| All files | P0 | Reference | 101 | 30 | 0 | 30 | 4 | 26 | 9,022/9,048 (99.713%) | 9,020/9,050 (99.669%) |
| All files | P0 | A | 3 | 0 | 0 | 0 | 0 | 0 | 8,163/8,163 (100.000%) | 8,163/8,163 (100.000%) |
| All files | NoV | Reference | 100 | 29 | 0 | 29 | 4 | 25 | 8,940/8,965 (99.721%) | 8,938/8,967 (99.677%) |
| All files | NoV | A | 3 | 0 | 0 | 0 | 0 | 0 | 8,078/8,078 (100.000%) | 8,078/8,078 (100.000%) |
| All files | -V | Reference | 101 | 30 | 0 | 30 | 4 | 26 | 9,020/9,046 (99.713%) | 9,018/9,048 (99.668%) |
| All files | -V | A | 3 | 0 | 0 | 0 | 0 | 0 | 8,161/8,161 (100.000%) | 8,161/8,161 (100.000%) |
| All files | L | Reference | 101 | 30 | 0 | 30 | 4 | 26 | 9,020/9,046 (99.713%) | 9,018/9,048 (99.668%) |
| All files | L | A | 3 | 0 | 0 | 0 | 0 | 0 | 8,161/8,161 (100.000%) | 8,161/8,161 (100.000%) |

## What happened to the prior errors?

Only **covered** is a successful retained closure that now contains all the observed values. **Opened** means the published claim was withdrawn. Its subset **Open and contains all** still names each observed type. The remainder require the unknown alternative or lack named coverage.

| Guided | Prior errors | Covered | Ancestry | Opened | Open and contains all | Absent | Persistent | New |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Production | 15 | 2 | 0 | 13 | 0 | 0 | 0 | 0 |
| Library | 13 | 2 | 0 | 11 | 0 | 0 | 0 | 0 |
| All files | 30 | 4 | 0 | 26 | 0 | 0 | 0 | 0 |

## Evidence for the five test replacements

| Consumer | Patched symbol | Installer | Trace location and phase | Test | Definition |
|---|---:|---:|---:|---:|---:|
| `lektor.cli.build_cmd.<locals>._build.Builder` | `lektor.builder.Builder` | `mocker.patch` | L125 return, L125 start | [tests/test_cli.py · 83](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/tests/test_cli.py#L83) | [lektor/builder.py · 1055](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/lektor/builder.py#L1055) |
| `lektor.cli.deploy_cmd.publish` | `lektor.publisher.publish` | `mocker.patch` | L195 return | [tests/test_cli.py · 91](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/tests/test_cli.py#L91) | [lektor/publisher.py · 903](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/lektor/publisher.py#L903) |
| `celery.app.base.Celery.setup_security.setup_security` | `celery.security.setup_security` | `patch` | L609 return | [t/unit/app/test_app.py · 113](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/app/test_app.py#L113) | [celery/security/__init__.py · 44](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/security/__init__.py#L44) |
| `celery.app.builtins.add_group_task.<locals>.group.maybe_signature` | `celery.canvas.maybe_signature` | `self.patching` | L140 return, L140 start | [t/unit/app/test_builtins.py · 93](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/app/test_builtins.py#L93) | [celery/canvas.py · 2354](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/canvas.py#L2354) |
| `celery.app.trace.build_tracer.<locals>.trace_task.signature` | `celery.canvas.maybe_signature` | `patch` | L401 return, L401 start | [t/unit/tasks/test_trace.py · 310](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/tasks/test_trace.py#L310) | [celery/canvas.py · 2354](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/canvas.py#L2354) |

The pinned test, binding, import or capture, use site and observed mock type agree at each coordinate. Across 213 pinned production files the check found no direct attribute assignments, deletions or literal reflective writes to the four symbol names. It also checked their original undecorated declarations. The package scan cannot exclude every dynamic alias. The captured data retain locations and event phases, without a per-event test identifier. This supports source-level attribution and does not establish which individual test generated each event.

A test patch to a class or function is a different event from a legitimate call that passes a mock as an argument. This distinction accounts for three additional mock-valued callbacks in the strict count. The dynamic class created from a stubbed dependency also stays in that count. There is no rule ignoring a type solely because its name includes `Mock`.

## All residual coordinates in the paired guided runs

The full column includes tests. A dash means no residual at that site in that build, or an inapplicable test-only coordinate. The [arm-level ledger](scale3_s6a_type_incidents.csv) retains individual predictions, observations, before and after missed sets, widths, and dispositions for the comparison arms.

| Coordinate | Missing type | Cause or boundary | Full → A | Library → A | Evidence |
|---|---:|---:|---:|---:|---:|
| `celery.app.trace.build_tracer.task_after_return` | `unittest.mock.Mock` | callback input | open | open | [t/unit/tasks/test_trace.py · 97-102](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/tasks/test_trace.py#L97-L102)<br>[celery/app/trace.py · 360-368](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/app/trace.py#L360-L368) |
| `celery.app.trace.build_tracer.task_before_start` | `unittest.mock.Mock` | callback input | open | open | [t/unit/tasks/test_trace.py · 61-66](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/tasks/test_trace.py#L61-L66)<br>[celery/app/trace.py · 360-368](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/app/trace.py#L360-L368) |
| `celery.app.trace.build_tracer.task_on_success` | `unittest.mock.Mock` | callback input | open | open | [t/unit/tasks/test_trace.py · 69-74](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/tasks/test_trace.py#L69-L74)<br>[celery/app/trace.py · 360-368](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/app/trace.py#L360-L368) |
| `celery.worker.control.registered.<locals>._extract_info.taskinfoitems` | `builtins.list` | captured input | open | — | [celery/worker/control.py · 436-455](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/worker/control.py#L436-L455) |
| `tests.admin.test_api.test_eventstream_yield_bytes.<locals>.testfunc.<return>` | `NoneType` | generator exit | covered | — | [tests/admin/test_api.py · 85-96](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/tests/admin/test_api.py#L85-L96) |
| `t.unit.concurrency.test_prefork.test_AsynPool.test_gen_not_started.<locals>.gen.<return>` | `NoneType` | generator exit | covered | — | [t/unit/concurrency/test_prefork.py · 200-210](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/concurrency/test_prefork.py#L200-L210) |
| `celery.events.state.State._create_dispatcher.<locals>._event.<return>` | `NoneType` | handled fallthrough | covered | covered | [celery/events/state.py · 540-559](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/events/state.py#L540-L559)<br>[celery/events/state.py · 630-635](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/events/state.py#L630-L635) |
| `celery.platforms.Pidfile.read_pid.<return>` | `NoneType` | handled fallthrough | covered | covered | [celery/platforms.py · 155-167](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/platforms.py#L155-L167)<br>[celery/platforms.py · 748-769](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/platforms.py#L748-L769) |
| `celery.app.utils.detect_settings.info` | `celery.app.utils.settings_info_t` | incomplete assignment join | open | open | [celery/app/utils.py · 220-227](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/app/utils.py#L220-L227)<br>[celery/app/utils.py · 246-267](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/app/utils.py#L246-L267) |
| `celery.canvas._chain.prepare_steps.use_link` | `NoneType` | incomplete assignment join | open | — | [celery/canvas.py · 913](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/canvas.py#L913)<br>[celery/canvas.py · 1121-1123](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/canvas.py#L1121-L1123) |
| `celery.canvas._chain.run.use_link` | `NoneType` | incomplete assignment join | open | — | [celery/canvas.py · 913](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/canvas.py#L913)<br>[celery/canvas.py · 1017-1019](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/canvas.py#L1017-L1019) |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_apply.A` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 339](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L339)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_apply.D` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 343](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L343)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with.b1s1` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 279](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L279)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with.b1s2` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 282](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L282)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with.b2s1` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 285](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L285)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with.b2s2` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L288)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_steps_added_to_unclaimed.xxA` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 222](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L222)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_topsort_raises_KeyError.Step` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 306](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L306)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_ConsumerStep.test_start_no_consumers.Step` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 145](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L145)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_ConsumerStep.test_start_stop_shutdown.Step` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 126](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L126)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_Step.test_blueprint_name.X` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 64](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L64)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `t.unit.worker.test_bootsteps.test_Step.test_blueprint_name.Y` | `celery.bootsteps.StepType` | inherited metaclass | open | — | [t/unit/worker/test_bootsteps.py · 69](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/worker/test_bootsteps.py#L69)<br>[celery/bootsteps.py · 266-288](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/bootsteps.py#L266-L288) |
| `celery.app.utils.bugreport.celery` | `.celery` | module replacement | open | open | [celery/app/utils.py · 351](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/app/utils.py#L351)<br>[celery/__init__.py · 149-153](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/__init__.py#L149-L153) |
| `t.unit.utils.test_local.test_celery_import.test_import_celery.celery` | `.celery` | module replacement | open | — | [t/unit/utils/test_local.py · 347-355](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/utils/test_local.py#L347-L355)<br>[celery/__init__.py · 149-153](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/__init__.py#L149-L153) |
| `celery.concurrency.gevent.Timer.__init__._Greenlet` | `unittest.mock.Mock` | stubbed external base | open | open | [t/unit/concurrency/test_gevent.py · 29-39](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/concurrency/test_gevent.py#L29-L39)<br>[t/unit/conftest.py · 594-602](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/conftest.py#L594-L602)<br>[celery/concurrency/gevent.py · 35-41](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/concurrency/gevent.py#L35-L41) |
| `lektor.cli.build_cmd.<locals>._build.Builder` | `unittest.mock.MagicMock` | symbol patch | open | open | [tests/test_cli.py · 82-87](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/tests/test_cli.py#L82-L87)<br>[lektor/cli.py · 115-126](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/lektor/cli.py#L115-L126)<br>[lektor/builder.py · 1055](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/lektor/builder.py#L1055) |
| `lektor.cli.deploy_cmd.publish` | `unittest.mock.MagicMock` | symbol patch | open | open | [tests/test_cli.py · 90-94](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/tests/test_cli.py#L90-L94)<br>[lektor/cli.py · 239-262](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/lektor/cli.py#L239-L262)<br>[lektor/publisher.py · 903](https://github.com/lektor/lektor/blob/74bce9096116caffe27ab69327ed4ba274e66e1e/lektor/publisher.py#L903) |
| `celery.app.base.Celery.setup_security.setup_security` | `unittest.mock.MagicMock` | symbol patch | open | open | [t/unit/app/test_app.py · 113-118](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/app/test_app.py#L113-L118)<br>[celery/app/base.py · 637-638](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/app/base.py#L637-L638)<br>[celery/security/__init__.py · 44](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/security/__init__.py#L44) |
| `celery.app.builtins.add_group_task.<locals>.group.maybe_signature` | `unittest.mock.MagicMock` | symbol patch | open | open | [t/unit/app/test_builtins.py · 92-105](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/app/test_builtins.py#L92-L105)<br>[t/unit/conftest.py · 564-568](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/conftest.py#L564-L568)<br>[celery/app/builtins.py · 137-145](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/app/builtins.py#L137-L145)<br>[celery/canvas.py · 2354](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/canvas.py#L2354) |
| `celery.app.trace.build_tracer.<locals>.trace_task.signature` | `unittest.mock.MagicMock` | symbol patch | — | open | [t/unit/tasks/test_trace.py · 310-325](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/t/unit/tasks/test_trace.py#L310-L325)<br>[celery/app/trace.py · 384-385](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/app/trace.py#L384-L385)<br>[celery/app/trace.py · 509-535](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/app/trace.py#L509-L535)<br>[celery/canvas.py · 2354](https://github.com/celery/celery/blob/e54780f8003a16295ff91009f6eb380d8c0e1a06/celery/canvas.py#L2354) |

### Source interpretation

* **callback input** (3). An explicit Mock is supplied as a callback via a task decorator. The conditional read must allow more than the initial None.
* **captured input** (1). The comprehension captures a caller-provided list or a default tuple. The default alone does not close the formal.
* **generator exit** (2). The final resume can fall through after two yields. A yield is not a normal return. The test exhausts the iterator after two yields. The final resume falls through.
* **handled fallthrough** (2). A context manager suppresses the missing-file exception. Normal completion can return None. An unhandled group or missing worker fields can follow an exception handler and reach an implicit None.
* **incomplete assignment join** (3). A tuple assignment replaces the initial None with a named tuple. The known initial arm cannot close over missing assignments. Options can leave the instance field at None before a conditional assignment of True.
* **inherited metaclass** (12). A local subclass inherits its base's metaclass. The ordinary type constructor is not an exhaustive type for the class object.
* **module replacement** (2). The package replaces its module with a customized module object. A static module label cannot certify the eventual local import.
* **stubbed external base** (1). Tests substitute an external dependency. The class statement inherits from a dynamic base. No patch to this production class binding is established, so this counts against the real-runtime stratum.
* **symbol patch** (5). Callback tests patch the function. The tracer caches the module attribute under a different name and calls it from the nested task. The build test patches the class before CLI invocation and inspects the call. A function-local import supplies the captured binding. The deploy test patches the publisher before invoking the CLI and checks the arguments. The command imports the function locally. The fixture installs a MagicMock through monkeypatch.setattr. A local import becomes a free variable in the group task. The test decorates its invocation with patch and checks the mock call. The method loads a local from-import at invocation time.

## Reproduction

* [Reference flag evidence](scale3_s2r_flag_evidence.json), [Study A flag evidence](scale3_s6a_flag_evidence.json) and [source pins, file hashes and trace evidence](scale3_type_provenance.json)
* [Reference flag ledger](scale3_s2r_flag_details.csv), [Study A flag ledger](scale3_s6a_flag_details.csv), [project denominators](scale3_s6a_strata.csv) and [pooled rates](scale3_s6a_strata_totals.csv)
* Run `python -m scripts.s3.study_provenance`, then `python -m scripts.s3.study_strata s2r`, `python -m scripts.s3.study_strata s6a` and `python -m scripts.s3.report_strata`. The first step validates the released evidence. A source rebuild additionally needs the original pinned trees and capture files. These steps read no holdout projects.
