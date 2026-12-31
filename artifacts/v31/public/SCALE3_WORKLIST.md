# Pyxis 3.1 · S4b · Measuring K = 512 under the native cluster limit

[Registration](SCALE3_REGISTRATION.md) · [Frozen sources](scale3_source_manifest.json) · [First failed attempt](scale3_cluster_accounting.json) · [Measurement adapter](../../../scripts/s3/cluster_accounting.py)

## What happened

The first Celery full-build L launch at K = 512 completed the solver and stopped in [post-solve validation](../../../scripts/v31/s3_solve.py#L115) before saving a treatment or scoring the output. The selected prefix and the native scheduled count differed. Its process used **1,532.812296 CPU seconds** and **8,645.212232 elapsed seconds**. The process log and exit status are retained. This measurement update came after scoring the protected K = 200 anchors.

The native [worklist](../../../pythonstan/tcb_core/backfill/demand_producer_worklist.py#L88) groups descriptors by upstream producer, sorts the groups and passes through at most **250 groups**. This is a separate constraint from K. A group can cover many descriptors. For K up to 200 the number of groups cannot exceed the ceiling. At 512 the effect depends on which descriptors share producers.

## Recovery rule

Keep every successful treatment. Rerun any missing 512 row with the same source, decisions, plan, inputs, uniform or role-based priorities, local limits, group ceiling and scoring code. A process already in flight can finish normally. If it fails the same check, retain its cost and use the same recovery rule. There is no second selection of successful outcomes.

The adapter watches the immutable ordered groups returned by the registered worklist and returns the same object. After the solve it requires the recorded visits to be a prefix of those exact descriptors. It checks the original event, statement IDs and both counter totals. Missing groups can explain a shortfall only when the worklist contains exactly 250 groups. No scheduling choice, graph, query, role, observation or model request changes.

## Accounting identities

| Quantity | Meaning |
|---|---|
| Outside K | Eligible descriptors beyond the selected prefix |
| Selected | The first min(K, eligible) descriptors in the registered order |
| Withheld | Selected descriptors absent from the bounded producer worklist |
| Issued | Descriptors present in the ordered native groups |
| Visited | Issued descriptors the solver processed, including consumers served by reuse |
| CPU deferred | The unvisited suffix of the native worklist |

For every row, **selected = withheld + issued** and **issued = visited + CPU deferred**. The native time counter measures the local pass. It is distinct from measured solver CPU. The resulting tables expose actual visits and both reasons for missed visits.

For compatibility with the original S2R comparisons, the outer `local_budget` counters describe the selected prefix. The original `refinement_budget` event remains intact in the native telemetry. When any selected descriptors are withheld, `schedule.cluster_accounting` also records the exact native counters, ordered group memberships, withheld indices and CPU-deferred indices. The frozen CSV field `deadline` is mechanically selected minus visited. It includes withheld descriptors and cannot alone measure CPU exhaustion. The separate cluster table splits these causes.

No engine or registered experiment file changes. All 613 source hashes, 286 planned treatment identities, 5,967 replacement operations and the 48-project blind boundary remain as registered. All follow-up runs use zero additional tokens.
