# Scale-3 · S3 input alignment

[S2R preflight](SCALE3_S2R_PREFLIGHT.md) · [Original lock](https://github.com/lkgv/PythonStAn/tree/d8d94899fb91011caa54c175552c7e60204675d5) · [Audit receipt](scale3_alignment_adapter.json)

## When the problem was found

The initial Lektor full-build P0 invocation stopped with `Foreign source snapshot` during configuration, before the solver started. The initial run had already reached inference, B and other comparisons on the development set. No treatment output was discarded to choose between competing scores. The same problem applies to every treatment that instantiates a seed injector on a full Scale-3 build. The library and Dev-6 launch paths already used their own call objects.

The production directory is parsed independently of each full build. The registered directory reader switched to the full index and left its tickets pointing at the earlier production parse. `PlannedSeed` checks object identity, so it correctly refused those tickets. The [input adapter](../../../scripts/s3/launch.py) restores the ordered, signed offer list onto the full parse before configuration. No registered module has been edited. The verifier, selection rules, budgets, decision decoder, provider jobs, accepted anchors and scoring code are unchanged. The amendment addresses an input construction failure and leaves all outcome comparisons and transcript samples in place.

## Verification

| Project | Original offers | Rebound to full objects | Static plans changed |
|---|---:|---:|---:|
| Supervisor | 1,155 | 1,155 | 0 |
| Lektor | 725 | 725 | 0 |
| Celery | 2,057 | 2,057 | 0 |
| **Total** | **3,937** | **3,937** | **0** |

The full and production parses retain separate hashes. The masked file list, paths and contents are checked against the independent source commitments. For each ticket, compare enclosing module, lexical owner, call kind, receiver, requested member, complete AST with positions, ticket ID, choices, extra candidates, weights and order. Recompute the complete static proposal list and verify the old plan byte for byte in canonical encoding. Only then call the existing injector with objects owned by the target index. The regression test rejects a changed receiver, member, argument or span, and demonstrates that the original objects still trigger the identity guard. All 17 adapter and registration tests passed. The two new Python files passed the boundary audit.

Rebinding source-level calls does not create IR statements. The earlier 20 generator-expression binding gaps remain reported. The original request counts, exposure history and holdout restriction still apply. This step makes zero extra model calls.

## Reproduction

From the public branch, verify the signed adapter receipt and the unchanged solver and initial request locks with Python 3.12.

```sh
python -m scripts.v31.s3_freeze
python -m scripts.v31.s3_commitments
python -m scripts.s3.launch
python -m pytest -q tests/soundness/test_full_build_rebind.py tests/soundness/test_s2r_registration.py
```

With the masked inputs, original decisions when applicable and staged B rows available, the full-build launcher accepts the same finite row names as the registered collector.

```sh
for project in 6 39 40
do
    python -m scripts.s3.launch --audit "$STAGING" "$project"
done
python -m scripts.s3.launch --build "$STAGING"
python -m scripts.s3.launch "$STAGING" s2r 39:full:P0:200
```

The launcher delegates the entire solve and measurement to the frozen collector. A completed row is validated on replay. An input rejection produces no treatment receipt.
