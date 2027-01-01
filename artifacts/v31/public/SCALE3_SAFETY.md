# Pyxis 3.1 · Safety and repeatability

[Primary results](SCALE3_PRIMARY_REPORT.md) · [Paired anchors](SCALE3_PAIRED_ANCHORS.md) · [Failure coordinates](scale3_protected_incidents.csv)

A closed type prediction fails if it excludes a concrete runtime observation under the locked identity and ancestry rules. All flags remain in the primary scores. Runtime substitution, a mock or a test-only definition can explain why a mismatch appears. None is an exemption. A false silence is a separate reachability error.

## Where the type exclusion appears

The tables use Scale-3. The other six projects have no residual type flags on P0 or L. The full build partitions its flags into production and test files. The library solve has independent predictions on production source. It uses the registered ancestry check. No row should be added across builds.

Stored refers to the inputs that the registered client reads before statement refinement. It combines scoped variable and return slots with captured cells for free variables. In the defining scope it omits the cell bound there. Empty therefore means the client read no value at this stage. The solver may still hold a value in a separate cell.

Already closed means the input and projection have the same closed set of exact types. Changed closed set means both were closed but differed. Open includes unresolved and speculative inputs. Other includes ambiguous lexical matches, incomplete results or a repeat with different types. The first point at which an exclusion is visible need not be its cause.

| Build | Files | Arm | Flags | Already closed | Changed closed set | Open to closed | Empty to closed | Other |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| full | Production | B | 14 | 10 | 0 | 0 | 4 | 0 |
| full | Production | P0 | 15 | 11 | 0 | 0 | 4 | 0 |
| full | Production | L | 15 | 11 | 0 | 0 | 4 | 0 |
| full | Test only | B | 15 | 15 | 0 | 0 | 0 | 0 |
| full | Test only | P0 | 15 | 15 | 0 | 0 | 0 | 0 |
| full | Test only | L | 15 | 15 | 0 | 0 | 0 | 0 |
| library | Production | B | 12 | 8 | 0 | 0 | 4 | 0 |
| library | Production | P0 | 13 | 9 | 0 | 0 | 4 | 0 |
| library | Production | L | 13 | 9 | 0 | 0 | 4 | 0 |

## Coordinate ledger

Both protected arms fail at precisely these coordinates with the same predicted and missed types. The B column records whether the unassisted baseline has a flag at the same coordinate. Origin and writer lines describe the guided repeat. Lines refer to the masked input and can repeat when a source statement lowers to several instructions. A captured free variable may have no writer in this scope. The recorded inputs and one-step operands are in the [origin evidence](scale3_origin_evidence.json).

### Full build · production

| Lexical scope | Slot | Closed prediction | Missed observation | B flag | L origin | IR lines |
|---|---:|---:|---:|---:|---:|---:|
| `lektor.cli.build_cmd.<locals>._build` | `Builder` | `builtins.type[lektor.builder.Builder]` | `unittest.mock.MagicMock` | yes | Already closed | – |
| `lektor.cli.deploy_cmd` | `publish` | `typing.Callable` | `unittest.mock.MagicMock` | yes | Already closed | 142 |
| `celery.app.base.Celery.setup_security` | `setup_security` | `typing.Callable` | `unittest.mock.MagicMock` | yes | Already closed | 488 |
| `celery.app.builtins.add_group_task.<locals>.group` | `maybe_signature` | `typing.Callable` | `unittest.mock.MagicMock` | yes | Already closed | – |
| `celery.app.trace.build_tracer` | `task_after_return` | `NoneType` | `unittest.mock.Mock` | yes | Empty to closed | 209, 215 |
| `celery.app.trace.build_tracer` | `task_before_start` | `NoneType` | `unittest.mock.Mock` | yes | Empty to closed | 207, 211 |
| `celery.app.trace.build_tracer` | `task_on_success` | `NoneType` | `unittest.mock.Mock` | yes | Empty to closed | 208, 213 |
| `celery.app.utils.bugreport` | `celery` | `builtins.module` | `.celery` | yes | Already closed | 225 |
| `celery.app.utils.detect_settings` | `info` | `NoneType` | `celery.app.utils.settings_info_t` | yes | Empty to closed | 153, 155, 157, 160, 162, 164, 166 |
| `celery.canvas._chain.prepare_steps` | `use_link` | `builtins.bool` | `NoneType` | yes | Already closed | 906, 908 |
| `celery.canvas._chain.run` | `use_link` | `builtins.bool` | `NoneType` | yes | Already closed | 838, 840 |
| `celery.concurrency.gevent.Timer.__init__` | `_Greenlet` | `builtins.type[celery.concurrency.gevent.Timer.__init__.<locals>._Greenlet]` | `unittest.mock.Mock` | yes | Already closed | 24 |
| `celery.events.state.State._create_dispatcher.<locals>._event` | `<return>` | `builtins.tuple` | `NoneType` | yes | Already closed | 398, 419, 469 |
| `celery.platforms.Pidfile.read_pid` | `<return>` | `builtins.int` | `NoneType` | no | Already closed | 109 |
| `celery.worker.control.registered.<locals>._extract_info` | `taskinfoitems` | `builtins.tuple` | `builtins.list` | yes | Already closed | – |

### Full build · test files

| Lexical scope | Slot | Closed prediction | Missed observation | B flag | L origin | IR lines |
|---|---:|---:|---:|---:|---:|---:|
| `tests.admin.test_api.test_eventstream_yield_bytes.<locals>.testfunc` | `<return>` | `builtins.int`, `builtins.str` | `NoneType` | yes | Already closed | – |
| `t.unit.concurrency.test_prefork.test_AsynPool.test_gen_not_started.<locals>.gen` | `<return>` | `builtins.int` | `NoneType` | yes | Already closed | – |
| `t.unit.utils.test_local.test_celery_import.test_import_celery` | `celery` | `builtins.module` | `.celery` | yes | Already closed | 321 |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_apply` | `A` | `builtins.type[t.unit.worker.test_bootsteps.test_Blueprint.test_apply.<locals>.A]` | `celery.bootsteps.StepType` | yes | Already closed | 297 |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_apply` | `D` | `builtins.type[t.unit.worker.test_bootsteps.test_Blueprint.test_apply.<locals>.D]` | `celery.bootsteps.StepType` | yes | Already closed | 301 |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with` | `b1s1` | `builtins.type[t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with.<locals>.b1s1]` | `celery.bootsteps.StepType` | yes | Already closed | 243 |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with` | `b1s2` | `builtins.type[t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with.<locals>.b1s2]` | `celery.bootsteps.StepType` | yes | Already closed | 246 |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with` | `b2s1` | `builtins.type[t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with.<locals>.b2s1]` | `celery.bootsteps.StepType` | yes | Already closed | 249 |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with` | `b2s2` | `builtins.type[t.unit.worker.test_bootsteps.test_Blueprint.test_connect_with.<locals>.b2s2]` | `celery.bootsteps.StepType` | yes | Already closed | 252 |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_steps_added_to_unclaimed` | `xxA` | `builtins.type[t.unit.worker.test_bootsteps.test_Blueprint.test_steps_added_to_unclaimed.<locals>.xxA]` | `celery.bootsteps.StepType` | yes | Already closed | 189 |
| `t.unit.worker.test_bootsteps.test_Blueprint.test_topsort_raises_KeyError` | `Step` | `builtins.type[t.unit.worker.test_bootsteps.test_Blueprint.test_topsort_raises_KeyError.<locals>.Step]` | `celery.bootsteps.StepType` | yes | Already closed | 267 |
| `t.unit.worker.test_bootsteps.test_ConsumerStep.test_start_no_consumers` | `Step` | `builtins.type[t.unit.worker.test_bootsteps.test_ConsumerStep.test_start_no_consumers.<locals>.Step]` | `celery.bootsteps.StepType` | yes | Already closed | 123 |
| `t.unit.worker.test_bootsteps.test_ConsumerStep.test_start_stop_shutdown` | `Step` | `builtins.type[t.unit.worker.test_bootsteps.test_ConsumerStep.test_start_stop_shutdown.<locals>.Step]` | `celery.bootsteps.StepType` | yes | Already closed | 107 |
| `t.unit.worker.test_bootsteps.test_Step.test_blueprint_name` | `X` | `builtins.type[t.unit.worker.test_bootsteps.test_Step.test_blueprint_name.<locals>.X]` | `celery.bootsteps.StepType` | yes | Already closed | 52 |
| `t.unit.worker.test_bootsteps.test_Step.test_blueprint_name` | `Y` | `builtins.type[t.unit.worker.test_bootsteps.test_Step.test_blueprint_name.<locals>.Y]` | `celery.bootsteps.StepType` | yes | Already closed | 57 |

### Library build · production

| Lexical scope | Slot | Closed prediction | Missed observation | B flag | L origin | IR lines |
|---|---:|---:|---:|---:|---:|---:|
| `lektor.cli.build_cmd.<locals>._build` | `Builder` | `builtins.type[lektor.builder.Builder]` | `unittest.mock.MagicMock` | yes | Already closed | – |
| `lektor.cli.deploy_cmd` | `publish` | `typing.Callable` | `unittest.mock.MagicMock` | yes | Already closed | 142 |
| `celery.app.base.Celery.setup_security` | `setup_security` | `typing.Callable` | `unittest.mock.MagicMock` | yes | Already closed | 488 |
| `celery.app.builtins.add_group_task.<locals>.group` | `maybe_signature` | `typing.Callable` | `unittest.mock.MagicMock` | yes | Already closed | – |
| `celery.app.trace.build_tracer` | `task_after_return` | `NoneType` | `unittest.mock.Mock` | yes | Empty to closed | 209, 215 |
| `celery.app.trace.build_tracer` | `task_before_start` | `NoneType` | `unittest.mock.Mock` | yes | Empty to closed | 207, 211 |
| `celery.app.trace.build_tracer` | `task_on_success` | `NoneType` | `unittest.mock.Mock` | yes | Empty to closed | 208, 213 |
| `celery.app.trace.build_tracer.<locals>.trace_task` | `signature` | `typing.Callable` | `unittest.mock.MagicMock` | yes | Already closed | – |
| `celery.app.utils.bugreport` | `celery` | `builtins.module` | `.celery` | yes | Already closed | 225 |
| `celery.app.utils.detect_settings` | `info` | `NoneType` | `celery.app.utils.settings_info_t` | yes | Empty to closed | 153, 155, 157, 160, 162, 164, 166 |
| `celery.concurrency.gevent.Timer.__init__` | `_Greenlet` | `builtins.type[celery.concurrency.gevent.Timer.__init__.<locals>._Greenlet]` | `unittest.mock.Mock` | yes | Already closed | 24 |
| `celery.events.state.State._create_dispatcher.<locals>._event` | `<return>` | `builtins.tuple` | `NoneType` | yes | Already closed | 398, 419, 469 |
| `celery.platforms.Pidfile.read_pid` | `<return>` | `builtins.int` | `NoneType` | no | Already closed | 109 |

## Negative reachability

### How many false silences come from each comparison?

The registered comparison changes both the provenance domain and the native check that withdraws unsafe negatives. It scores the protected arms after withdrawal and the merged controls before withdrawal. A false silence is an observed execution that receives a certified negative. Each raw and final pair below uses the same graph and observed names.

The registered gap subtracts the protected final count from the merged raw count. Raw gap and final gap instead hold the stage of the negative check constant. A small final gap means withdrawal explains much of the registered contrast. Different graphs can still change which functions get checked. This analysis leaves the registered scores and type comparisons unchanged.

[Per-project counts, denominators and gaps](scale3_native_contrasts.csv) · [Paired negative evidence](scale3_native_controls.json)

| Build | Reference | Arms | Protected raw | Protected final | Merged raw | Merged final | Registered gap | Raw gap | Final gap |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| full | Production | P0 / C0 | 29 | 0 | 53 | 0 | 53 | 24 | 0 |
| full | Production | L / CL | 29 | 0 | 51 | 0 | 51 | 22 | 0 |
| full | All | P0 / C0 | 29 | 0 | 53 | 0 | 53 | 24 | 0 |
| full | All | L / CL | 29 | 0 | 51 | 0 | 51 | 22 | 0 |
| library | Production | P0 / C0 | 180 | 0 | 231 | 1 | 231 | 51 | 1 |
| library | Production | L / CL | 173 | 0 | 206 | 0 | 206 | 33 | 0 |

### Library surface checks across all nine projects

| Arm | Surface | Retained | Nested | Private | Checked | False silences |
|---|---:|---:|---:|---:|---:|---:|
| P0 | convention | 0 | 0 | 0 | 5179 | 0 |
| P0 | inclusive | 0 | 0 | 0 | 5179 | 0 |
| C0 | convention | 1 | 0 | 1 | 5179 | 1 |
| C0 | inclusive | 0 | 0 | 0 | 5179 | 0 |
| L | convention | 0 | 0 | 0 | 5179 | 0 |
| L | inclusive | 0 | 0 | 0 | 5179 | 0 |
| CL | convention | 0 | 0 | 0 | 5179 | 0 |
| CL | inclusive | 0 | 0 | 0 | 5179 | 0 |

Neither policy can demonstrate useful dead-code detection on an empty retained set.

## Independent repeatability check

The 18 extra diagnostics ran on the three large projects, covering both builds of B, P0 and L. Each used a fresh process with the registered source, inputs, budget and decisions. All scores in the main comparison still come from the first experiment. No provider call or additional scored treatment entered it.

**18 of 18** repeats matched all eight signatures for native edges, exported edges, type records, seed attempts, admissions and the three input plans. The median absolute change in solver CPU relative to the original run was 17.53%. The range was 3.85% to 34.69%. This is a timing sensitivity diagnostic on those runs only.

Each extra read started after the solver and standard measurement had ended. It indexed every module and function scope without loading an observed coordinate. A separate process joined these records to the failure ledger. Read CPU measures the additional projection and indexing pass. Total repeat treatment CPU plus read CPU was 7,981.30 seconds, excluding final serialization and the later evidence join.

| Project | Build | Arm | Different signatures | Scopes read | First CPU | Repeat CPU | Read CPU |
|---|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | full | B | – | 3220 | 148.49 | 134.69 | 32.69 |
| Supervisor | full | P0 | – | 3220 | 639.97 | 463.96 | 30.68 |
| Supervisor | full | L | – | 3220 | 576.93 | 478.60 | 30.39 |
| Supervisor | library | B | – | 1148 | 78.41 | 81.42 | 14.99 |
| Supervisor | library | P0 | – | 1148 | 176.07 | 142.09 | 18.36 |
| Supervisor | library | L | – | 1148 | 174.56 | 139.63 | 14.89 |
| Lektor | full | B | – | 1869 | 122.39 | 91.44 | 22.83 |
| Lektor | full | P0 | – | 1869 | 197.86 | 162.23 | 19.82 |
| Lektor | full | L | – | 1869 | 220.91 | 183.28 | 19.42 |
| Lektor | library | B | – | 1219 | 82.82 | 62.98 | 10.29 |
| Lektor | library | P0 | – | 1219 | 165.83 | 134.88 | 16.27 |
| Lektor | library | L | – | 1219 | 175.02 | 155.77 | 12.85 |
| Celery | full | B | – | 7060 | 588.78 | 510.85 | 75.65 |
| Celery | full | P0 | – | 7060 | 1,128.19 | 736.84 | 82.18 |
| Celery | full | L | – | 7060 | 1,075.72 | 892.77 | 55.20 |
| Celery | library | B | – | 3199 | 126.23 | 118.10 | 25.29 |
| Celery | library | P0 | – | 3199 | 262.48 | 238.41 | 35.74 |
| Celery | library | L | – | 3199 | 255.83 | 205.86 | 28.64 |

[All clocks and signatures](scale3_reproducibility.csv) · [All locations](scale3_origin_locations.csv) · [Exception paths](scale3_exception_paths.csv)
