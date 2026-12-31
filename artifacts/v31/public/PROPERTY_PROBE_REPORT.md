# M79 · Can a property receiver survive native dispatch and withdrawal?

31 December 2026 · Pyxis 3.1 · Controlled verification experiments

**Eight independent positive cases reached the native call table and the current client.** All eight target edges disappeared from both views on certificate deletion. The eight controls with the rule disabled or a wrong destination produced no such edge. This establishes that the path works in the tested cases. It does not estimate how often the model finds the path on a project.

## Mechanism

For an expression such as `self.part.tune(x)`, the original receiver must come from a physical construction. The verifier checks the actual initializer chain, current class order and getter, then follows an instance field to a second real object. A recognized setter may forward unrelated writes through a checked base class. The last attribute must resolve to an ordinary method with compatible arguments. A policy supplies a scope, span and destination. Scope identity, receiver and binding evidence are checked independently.

All successful probes depend on 14 current inputs. These comprise three call-target anchors, two producer anchors, three parameters, one constant-name field and five tuple positions. A claim adds exact support with an owned positive write. The original open port remains. A variable without exact allocation evidence, a changed namespace, an ambiguous path or an unmatched request provides no new authority. The rule never reads a speculative property frame for its value.

## Factorial control

The two programs differ in whether assignment passes through the reviewed setter chain. Each is solved with local refinement both enabled and disabled. Each setting receives four treatments, giving 16 fresh solver outputs. The table counts the specific method invocation in the test. Other calls remain in the programs.

| Treatment | Runs | Exact native and client | Still open | Removed after invalidation |
|---|---:|---:|---:|---:|
| Disabled | 4 | 0 | 0 | — |
| Wrong proposed method | 4 | 0 | 0 | — |
| Correct scope, span and target | 4 | 4 | 4 | 4 |
| Exhaustive static check | 4 | 4 | 4 | 4 |

Directed and exhaustive checks yield identical results in this control. The broader regression run passed 126 tests, including dependency changes and rejection of unsupported constructs. The small control has two programs with related source, so its 16 rows are repeated measurements. No significance interval over independent projects is claimed.

## Transfer experiment

The separate Furl study compares unchanged imports, positive class re-export alone, directed property proofs alone, both rules together and exhaustive property verification with the class rule. P0 and L retain their existing source choices. A stable call must have an owner after the final settlement and exact support at the physical statement. The experiment records intermediate coverage to catch proofs revoked after later propagation. A transient proof contributes no final edge. The paired project results will be recorded separately after all treatments complete.

[Probe receipts](property_probes.json) · [Source and nomination protocol](POSITIVE_NOMINATION_PLAN.md) · [Reconstruction](../../../scripts/v31/fp_property_probes.py)

Run `python -m scripts.v31.fp_property_probes` to verify the archived counts. In a test environment with the project dependencies, add `--repeat` to reconstruct all 16 solver results and compare their digest.
