# An optional view of asyncio event ownership

## Scope

The cross-version profiles at M35 exposed all five connected whole-graph misses. This follow-up is exploratory and aware of those discrepancies. The 160 public cases are development data. The checked six stripped libraries have no direct calls spelled asyncio.run, asyncio.gather or asyncio.create_task. We expect no production lift from this study. Avoid any provider request.

## Rule fixed before probing the additional programs

A synchronous function in source calls asyncio.run with a uniquely resolved local async coordinator. The input graph must have the explicit caller to coordinator relation. Within that coordinator, keep only locally resolved functions passed to create_task, nonempty gather calls and direct done callbacks on these tasks (including functools.partial). Also consider the shutdown resumption of a direct async generator pulled once by anext and not otherwise used. A second input graph pair must cover the coordinator to that callee. Decline unresolved, dynamic and ambiguous bindings. Return the root, coordinator, target, source lines and event kind as conditional evidence. The opt-in pair view adds a possible event-loop ancestor. It removes no existing pair. This view supplies no exact, reachability, or negative facts to the solver.

Report the union of original and additional pairs as the main estimate against the unchanged evaluator. Also count the original scheduling pairs that have no frame at that caller. No score may be substituted for the primary DynMicro target or for another arm. Recalculate all five M33 variants on all 160 inputs. Report gross gains, losses, extras and untouched cases. Confirm that the unmodified graph digest, case return checks, and sidecar-free source fingerprints match the previous evidence. Tests of shadowing and multiple definitions must include cases outside the benchmark.

## Independent mechanism checks

Pair each handwritten coordinator pattern with two import spellings and the same set of ordinary helper bodies. These are constructed tests of the mechanism, not unseen projects. The native graph comes from the unmodified default call graph client with local refinement off. Seal the source hashes, graph pairs and static predictions before running these new examples. Separately provide the transfer with a fixed overapproximation that connects the root to its coordinator and the coordinator to all declared helper functions. This is a diagnostic of sensitivity to input graph coverage. It receives no execution data.

Use the existing public synthetic profiler on CPython 3.12.14 and 3.13.5. Report all disagreements, unsupported additions and missed indirectly executed bodies. Include direct awaits, callbacks, shared generators, empty iteration, task factories hidden by aliases, branch-dependent behavior and generator lifecycle controls. Check for differences between versions. Additional post-observation changes must be labeled separately. A task owner is a plausible navigation edge, never a guarantee that a callback ran or that the direct scheduling invocation should be removed.
