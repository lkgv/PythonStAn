# Blinded type-prediction review cards

[Review sheet](type_review_cards.csv) contains six source-anchored predictions, with both independent reviewer columns marked **Unreviewed**. This is an exhaustive sample of the eligible pool from the two runtime-type pilot projects. Schedule contributes two local-variable predictions and PickleDB contributes four return-type predictions. All six candidates had unambiguous source anchors. Zero were excluded.

Eligibility requires an exact `(module, lexical_scope, var_location)` match between the [runtime observations](runtime_type_pilot_truth.json) and the [Target-0 type export](runtime_type_pilot_static_target0.json). Within each matched coordinate, the sheet retains inferred runtime type names whose canonical identity is absent from the observed names. The unobserved alternatives need a feasibility judgment. In particular, `typing.Callable` is a broader type than the observed `functools.partial`, and the sheet records the alternatives for reviewers to assess.

Each card points to the staged file and corresponding local binding, declaration, or explicit return lines. It includes the exact source text for those lines and their immediate neighbors. Selection uses the source digests recorded in the runtime pilot manifest. Candidate coordinates and types were sorted within deployment ID order, deduplicated, and shuffled with a local seed of 42. This changes presentation order only and preserves all eligible candidates.

## Independent review and scoring

Each reviewer should use **Feasible**, **False positive**, or **Unclear**. Use **Unreviewed** or an empty cell until an independent judgment is entered. Keep the original source coordinates and predicted alternatives when reviewing a copy of the sheet.

The [CSV scorer](score_manual_review.py) accepts the same `reviewer_a` and `reviewer_b` columns for future type and call-edge review sheets. It also accepts the column labels `Reviewer A` and `Reviewer B`. Each reviewer's observed precision is the feasible share among their decisive labels. The agreed-decisive precision uses cards the two reviewers independently marked with the same decisive label. Cohen's kappa uses all jointly labeled cards, treating Unclear as a third category. Empty and unreviewed cells are missing annotations. The scorer reports undefined ratios and kappa as JSON `null`, including when expected agreement is one.

```bash
python benchmark/dypybench/results/score_manual_review.py benchmark/dypybench/results/type_review_cards.csv
```

The current type sheet yields six cards, zero jointly labeled cards, and `null` for both precision and kappa. A hand-check fixture with paired labels `(Feasible, Feasible)`, `(False positive, False positive)`, `(Feasible, False positive)`, `(Unclear, Unclear)`, `(Unreviewed, Feasible)`, and `(Unreviewed, Unclear)` yielded reviewer precision of `2/3` and `1/2`, agreed-decisive precision of `1/2` across two cards, paired agreement of `3/4`, and kappa of `7/11`.
