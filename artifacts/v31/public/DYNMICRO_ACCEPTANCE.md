# DynMicro-160 · PASSED and frozen

The approved 31 December 2026 criteria are **at least 96.2% for the strict native graph and 99% for the event view**. Both pass without rounding. The M85 finite enumeration with the prospective unique-signature decoder is the accepted treatment. Further micro-tuning is frozen. Only already registered replication and audit work can contribute to the record. No micro result can release the 48 blind projects by itself.

| M85 policy | Strict native TP / FP / FN | Native F1 | Event TP / FP / FN | Event F1 | Body TP / FP / FN | Body F1 |
|---|---:|---:|---:|---:|---:|---:|
| P0 static | 477 / 21 / 27 | 95.210% | 498 / 9 / 6 | 98.516% | 499 / 3 / 5 | 99.205% |
| L original decoder | 477 / 16 / 27 | 95.687% | 496 / 6 / 8 | 98.608% | 497 / 0 / 7 | 99.301% |
| **L prospective decoder** | **482 / 16 / 22** | **96.208%** | **501 / 6 / 3** | **99.110%** | **502 / 0 / 2** | **99.801%** |

The previous 99.30% figure is the body view with the original decoder. The CSV has a separate events field, so the table reports both interpretations. Both clear 99% under the prospective decoder. Against P0 this treatment recovers five more native reference pairs and removes five extras. Native precision rises from 95.783% to 96.787%. Recall rises from 94.643% to 95.635%. All three rows keep 153 of 791 checked type coordinates closed, with zero observed exclusions, zero dead exits in 546 checks and zero false silences. Each treatment uses 160 programs and 504 whole-graph reference pairs.

The strict graph uses ordinary exported pairs. Event and body views have their own scoring rules. No supplemental body edge counts in the native gate. Same-line joint exact support remains 334 hits in all three rows. The micro gate certifies these development thresholds only. The held-out decision still requires the large-project mechanism comparisons and safety checks.

[Acceptance table](body_micro_acceptance.csv) · [Source graphs](body_scan_graphs.csv) · [Safety](body_scan_safety.csv) · [Detailed M85 study](FINITE_METHOD_REPORT.md)

Run `python -m scripts.v31.s3_micro_gate` for the exact fractional checks. The replay verifies the counts and thresholds without solver runs or provider calls.
