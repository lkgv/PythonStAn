# M83 · Which missing edges can be proved for one concrete entry?

**Twenty of L’s 32 missing pairs have statement-level support under a named no-argument entry.** This is a different semantic question from whole-project reachability. The ordinary graph remains at 472/504 true positives for each protected policy. No invocation-only edge enters the promotion gate.

## Paired results

For all 160 programs, use the unmodified M80 unified lowering, separate original and signature-decoded choices, and the exact same 504-pair reference. Each row has a separate comparison with its own prior graph. Each first column counts ordinary hits before adding the restricted entry evidence. The F1 column measures the union of the two graphs. It cannot qualify a native model benefit.

| Policy | Prior hits | Added hits | Combined TP / FP / FN | Combined F1 | Perfect programs |
| --- | ---: | ---: | ---: | ---: | ---: |
| B | 341 | 46 | 387 / 62 / 117 | 81.22% | 48 |
| U | 460 | 26 | 486 / 18 / 18 | 96.43% | 134 |
| P0 | 472 | 22 | 494 / 21 / 10 | 96.96% | 137 |
| L | 472 | 20 | 492 / 16 / 12 | 97.23% | 137 |
| C0 | 470 | 22 | 492 / 23 / 12 | 96.57% | 136 |
| CL | 470 | 20 | 490 / 18 / 14 | 96.84% | 136 |
| −A | 472 | 20 | 492 / 16 / 12 | 97.23% | 137 |
| −V | 472 | 20 | 492 / 16 / 12 | 97.23% | 137 |
| −O | 472 | 22 | 494 / 21 / 10 | 96.96% | 137 |
| L, −A or −V with alternate decoder | 477 | 20 | 497 / 16 / 7 | 97.74% | 142 |
| CL with alternate decoder | 475 | 20 | 495 / 18 / 9 | 97.35% | 141 |

## Where the support came from

The rule completed on 58 programs and yielded 172 statements for 168 normalized program–pair observations. All 168 appear in the reference. For L, 50 statement records lacked previous support in the native store. Projecting the new evidence onto each ordinary support relation would add 50 observed raw pairs, 27 client-exact pairs and 51 joint pairs. These overlap and must never be summed. The two protected policies end with identical supplemented exact and joint hits, 486 and 377. Their agreement and the larger gain for B point to shared deterministic verification as the source of this improvement.

The other 102 inputs consist of 85 incomplete source proofs, 15 deferred-control cases, one module-name collision and one unsupported compilation layout. Nine data inputs participated. This experiment may use resources belonging to the specified invocation. The coupled native protocols do not receive those resources.

## Integrity checks

All 1,496 solves retain their ordinary snapshot digest across the native graph, exported graph, types and function verdicts. The 56 alternate-decoder reruns change 14 programs in four arms. The verifier derives calls from signed input and checks their IR coordinates, file identity, revision and consumed data. The invocation view is a separate publication. Invalidation and stale-source cases must fail closed. No live model calls were made.

The first comparison used raw pair names against the normalized evaluator table. Its equality assertion failed. The corrected evaluator applies the existing case symbol table and excludes self edges consistently from both sides. Raw statements and normalized outcomes remain separately available. No solver row or label was edited.

[Plan](INVOCATION_STORAGE_PLAN.md) · [Per-program receipts](invocation_receipts.json) · [M80 reference](DECORATOR_STAGE_REPORT.md). Replay with `python -m scripts.v31.fp_invocation_receipts`. The public replay checks the original publications, source-addressed evidence and arm invariance, then recomputes the table.
