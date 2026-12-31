# Pyxis 3.1 M81 · One admitted name, two different atoms

31 December 2026 · Offline comparison with M80 · DynMicro-160

**The corrected atom improves Pyxis-0 by one ordinary pair.** The original model response supplied no valid symbol at the affected position. Pyxis-LLM therefore remains at 472 hits and 16 extra pairs. A separate decoder experiment improves from 477 to 478 hits. Neither protected arm gains a new exact call through this rule.

## The entire change

Seven of 1,496 paired receipts changed in the admission and graph comparison. The other 1,489 retained the same decisions, admitted atoms and graphs. All seven changes involve d8_05, one registry program. The 1,496 runs include 1,440 original solves and 56 display-name decoder repeats. A decoder total replaces its 14 affected programs within the corresponding arm.

The producer is a global name rebound by a decorator. The original guard accepted a placeholder instance for that name. The opt-in guard checks the underlying function, module binding, decorator input and normal return, then replaces the placeholder in the proposal. The local decision about which registry member to call is still uncertain. The candidate stays in the speculative layer.

| Receipt family | Changed runs | New admission | New call in native storage |
|---|---:|---|---|
| P0 and −O | 2 | Function instead of instance | HeuristicSeed |
| L, −A and −V with decoder | 3 | Function instead of instance | HeuristicSeed |
| Original C0 and CL with decoder | 2 | Function instead of instance | Exact under collapse |
| Original L, −A, −V and CL | 0 | Invalid symbol remains unselected | None |

Every affected run retained one attempt and one admission at the same statement. The change makes `main.entry → plugins_hub.jwt_guard` callable at line 15. Its call to `builtins.len` at line 11 also becomes visible in the client. The second edge was already exact in ordinary storage, is external to the project and adds no benchmark hit. The audit checks that the prior storage contained this edge.

## Ordinary graph with the original choices

There are 504 case-local reference pairs. Extra pairs are predictions unmatched by the reference. Perfect means all pairs match on that program.

| Arm | Hits | Extra | Missing | Perfect / 160 | F1 |
|---|---:|---:|---:|---:|---:|
| B | 341 | 62 | 163 | 16 | 75.193% |
| U | 460 | 18 | 44 | 117 | 93.686% |
| Pyxis-0 | 473 | 21 | 31 | 126 | 94.790% |
| Pyxis-LLM | 472 | 16 | 32 | 123 | 95.161% |
| Collapsed static | 471 | 23 | 33 | 125 | 94.389% |
| Collapsed model | 470 | 18 | 34 | 122 | 94.758% |
| −A | 472 | 16 | 32 | 123 | 95.161% |
| −V | 472 | 16 | 32 | 123 | 95.161% |
| −O | 473 | 21 | 31 | 126 | 94.790% |

The locked model has five fewer extra pairs and one fewer observed pair than the static arm. F1 is higher by 0.372 percentage points. With the separate display-name decoder the model reaches 478 / 16 / 26 and 95.792% F1, with 129 perfect programs. It reaches the same 459 exact and 326 jointly exact hits as both original protected policies. Neither version clears the 99% ordinary graph threshold.

## Safety and attribution

| Arm | Admitted | Closed | Violations | Dead exits / 546 | False silences | Retained decoys / 166 |
|---|---:|---:|---:|---:|---:|---:|
| P0 | 76 | 153 | 0 | 0 | 0 | 63 |
| L | 67 | 153 | 0 | 0 | 0 | 64 |
| L with decoder | 75 | 153 | 0 | 0 | 0 | 64 |
| C0 | 76 | 254 | 3 | 0 | 8 | 126 |
| CL | 67 | 252 | 3 | 0 | 7 | 127 |

The correctly selected registry target in the two collapsed rows is an example of provenance loss even though this particular target is observed. The collapsed safety failures above are aggregate measurements. They cannot be attributed to this individual call. The focused checks passed 42 tests. Zero live requests and no transfer labels were used.

## Evidence and replay

[Plan](DECORATED_SEED_PLAN.md) · [Complete changed admissions](decorated_admissions.json) · [Paired micro results](body_rebound.json) · [Every changed pair](body_rebound_changes.csv) · [Graphs](body_rebound_graphs.csv) · [Safety](body_rebound_safety.csv) · [Paired statistics](body_rebound_inference.csv)

Run `python -m scripts.v31.fp_rebound_evidence` and `python -m scripts.v31.fp_rebound_tables` to verify the public comparison. The first command checks both graph layers and the actual admitted atom. The second compares every policy with the common M80 stages. Keep the rule opt-in and separate the model's original decision from later decoder experiments.
