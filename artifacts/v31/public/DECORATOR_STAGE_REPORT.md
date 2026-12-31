# Pyxis v3.1 M80 · Where the original function went

31 December 2026 · Common transfer repair · No new model calls

**The Furl library recovered five observed calls in both policies.** Each of those five pairs reached exact statement storage and exact export. The initial repair also introduced 15 unmatched pairs because the shared decorator's return values merged across applications. The fix should be evaluated together with the follow-up precision experiment. On DynMicro, one more already-exported call is jointly exact. Native exported F1 stays at 95.161% for L.

## Diagnosis and controlled change

The function-constraint pass recorded the undecorated function in a private stage slot. The later lifecycle pass moved that definition to a second spelling, leaving the decorator application with the original, unpopulated operand. Both passes now derive the same key from the definition statement and stage number. A decorated name may still denote a replacement or a wrapper. The compiler neither skips the decorator nor assumes it returns its argument.

Two snapshots differing in these lowering files were compared before propagation. Each input has the same source fingerprint, source constraint count and lifecycle maps by size. Every affected first argument now has the intended stage identity. The complete pre-solve comparison covers 172 input trees per version. The full-project and library inputs overlap.

| Inputs | Trees | Constraints | Lifecycle entries | Conflicting stage names | Affected trees |
|---|---:|---:|---:|---:|---|
| Dev-6 with tests | 6 | 311,099 | 48 | 36 | 31 DiskCache test definitions and five Furl validators |
| Library-only | 6 | 125,390 | 13 | 5 | Furl |
| DynMicro | 160 | 12,568 | 15 | 3 | d1_18 and d8_05 |

## Furl library

Scores use 251 observed production pairs. Joint requires exact support from native storage and the client on a shared caller, callee and line. Witnessed share divides hits by total exports. Unmatched means outside this reference. Feasibility under every possible input is unknown.

| Version | Policy | Hits / exports | Recall | Witnessed share | Unmatched | Exact hits / exports | Joint hits | Placed / admitted | CPU seconds |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Corrected receiver baseline | P0 | 152 / 246 | 60.56% | 61.79% | 94 | 102 / 182 | 79 | 39 / 58 | 44.18 |
| Unified stages | P0 | 157 / 266 | 62.55% | 59.02% | 109 | 107 / 202 | 84 | 39 / 53 | 46.04 |
| Corrected receiver baseline | L | 156 / 237 | 62.15% | 65.82% | 81 | 102 / 182 | 79 | 34 / 54 | 59.62 |
| Unified stages | L | 161 / 257 | 64.14% | 62.65% | 96 | 107 / 202 | 84 | 34 / 49 | 52.09 |

Placement counts source candidates. Admission counts successful native operations after binding, including multiple effects of one source candidate. All four runs remained at 65 closed production sites, zero recorded closed-type violations, dead exits and false silences. A single CPU observation per cell cannot establish a speed advantage.

The exact call table and current client each gained 25 triples and lost zero. Those triples represent 20 unique pairs. Only five pairs matched the reference, a 25% witnessed share on additions. The same shared return contributes each of five validators to each consuming callsite. They must be separated by the actual passed function for a proved identity decorator.

| Five-hop relation | Supported | Shortcut only | Unmatched | Predictions | Supported share |
|---|---:|---:|---:|---:|---:|
| P0 baseline | 473 | 133 | 728 | 1,334 | 35.46% |
| P0 unified | 534 | 179 | 831 | 1,544 | 34.59% |
| L baseline | 502 | 38 | 456 | 996 | 50.40% |
| L unified | 578 | 66 | 557 | 1,201 | 48.13% |

The normalized five-hop reference contains 1,978 relations. A shortcut-only prediction has matched endpoints but lacks the required support along the path. All stage gains belong to the shared transfer. Neither policy earns a marginal exact gain over the other.

## DynMicro

1,496 receipts cover 160 programs × nine arms and 56 separate decoder repeats. The comparison includes all 504 unique case-local reference pairs. Only two programs changed state. On d1_18, the call from `main.run_unwrapped` to `kernels.raw_fast_kernel` gained native exact support in the affected arms. The export already contained it. On d8_05, changes to the type facts left the edge set unchanged.

| Policy | TP / FP / FN | Whole F1 | Exact hits | Joint hits | Closed / type violations | False silences | Retained decoys |
|---|---:|---:|---:|---:|---:|---:|---:|
| P0 | 472 / 21 / 32 | 94.684% | 459 | 326 | 153 / 0 | 0 | 63 / 166 |
| L | 472 / 16 / 32 | 95.161% | 459 | 326 | 153 / 0 | 0 | 64 / 166 |
| L with display-name decoder | 477 / 16 / 27 | 95.687% | 459 | 326 | 153 / 0 | 0 | 64 / 166 |

Both protected policies retained one additional closed site and one additional joint hit compared with the prior coupled run. All protected normal-exit checks passed. With identical paired admissions, C0 and CL recorded three type violations each, plus eight and seven false silences respectively. Counts remain separate from the conditional entry and body-observation experiments.

## Replay and decision

[Lowering plan](DECORATOR_AUDIT_PLAN.md) · [Slot census](decorator_slots.json) · [Library receipts and exact triple transitions](lowering_library.json) · [Per-case micro panel](body_unified.json) · [Graphs](body_unified_graphs.csv) · [Safety](body_unified_safety.csv) · [Changed observations](body_unified_audit.csv) · [Changed pairs](body_unified_changes.csv) · [Paired inference](body_unified_inference.csv)

Run the three offline modules `scripts.v31.fp_decorator_footprint`, `scripts.v31.fp_lowering_library` and `scripts.v31.fp_lowering_tables` with `python -m`. The 125 focused tests include real replacement, stacked decorator and wrapper cases. The frontend has updated generator lowering since the earlier baseline. Statement addresses for new runs are regenerated from exact original source spans. The refreshed addresses differ at 80 WTForms keys in each mode and zero elsewhere. Earlier scores continue to use their own compiler's addresses.

**Decision** · Retain the common operand fix. Evaluate return precision and decorated-function suggestions independently. The existing promotion gate stays in place.
