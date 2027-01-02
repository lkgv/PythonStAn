# S6D23 · Secondary analyses specified before scoring

These checks explain the [locked All-9 comparison](SCALE3_VERIFYGATE_REGISTRATION.md). They were written during the run, **after** pilot experiments and **before** the first matrix score. The [original protocol](../../../scripts/s3/coupled9/PROTOCOL.md) determines the comparison. The secondary analyses cannot admit a proof, change a threshold or select a solver.

The [independent constructor experiments](SCALE3_VERIFYGATE_CONSTRUCTORS.md) identified two opposite risks. An overly broad refusal can hide a provable execution. An initializer edge can also be present when control never gets to the use of the object. That distinction motivates the tests below. The experimental engine remains outside the registered matrix.

## Four questions

1. **Are pooled gains distributed across projects?** For L versus each of -V, Allocate and P0, the [sensitivity plan](scale3_s6d23_sensitivity_plan.json) shows paired wins, ties, losses, ranges, medians, project means and nine leave-one-out estimates. Each swap exchanges the entire project pair, including the export denominator. The two-sided count includes equality and all 512 masks. Report the Holm adjustment over both views, three controls and two rates. These are descriptive robustness checks on a development sample with no random assignment.
2. **Could class-private names affect a proof?** The [lexical plan](scale3_s6d23_lexical_plan.json) ties source constructs to the host, target, frames and caller of an audited use. It distinguishes private formals, keywords and attributes. It also reports ambiguity, missing locations and the scope of the source scan. An unexposed receipt is cleared only for this specific issue.
3. **How much Joint credit depends on a preceding construction?** The [allocation plan](scale3_s6d23_allocation_plan.json) examines bound aliases, driver applications and self calls separately. It groups evidence by line, then projects to pairs. For each group remove every exposed line in both arms, then apply a second test removing any exposed pair. Either deletion can erase valid, independent support. Neither predicts downstream changes that could follow from reanalysis. Treat the figures as sensitivity to evidence removal.
4. **Was an additional Joint hit previously visible?** The [provenance plan](scale3_s6d23_provenance_plan.json) follows observed and unwitnessed pairs from each control into L. A transition from absent to Joint adds a previously absent export. A transition from client-only Exact to Joint strengthens its recorded support without increasing recall. A change of evidence state cannot identify which internal event caused the change.

Full and Library represent overlapping populations and keep separate denominators. All-files Full, the original mixed-build 599 cohort, earlier Mono losses and the isolated PyJWT solves are additional diagnostic views. None supplies new holdout data.

## Linking the historical cases

The [cohort linkage](scale3_s6d23_cohort_plan.json) applies the fourth check to the original 599 pairs. It uses the signed historical identity in each of the twelve arms. This separates a Joint hit that both arms already had from a gain over the matched control. The same canonical pair may be present in the other build, which is checked independently. Historical statement and allocation identifiers stay in their original build. An observation missing from the other build is recorded separately.

## Reading the states

A native Exact pair is present in the statement-level graph with Exact provenance. A client Exact pair has an Exact call-graph export. Client Exact may express the target conditional on reaching the call. Joint requires a line shared by both kinds of Exact evidence. A weak export has no client Exact evidence for that pair. A native call can also remain unexported.

| State | Client export | Native Exact | Same-line Joint |
|---|---|---|---|
| joint | Exact | yes | yes |
| different_lines | Exact | yes | no |
| client_only | Exact | no | no |
| weak_with_native | weak | yes | no |
| weak_only | weak | no | no |
| native_unexported | none | yes | no |
| absent | none | no | no |

The target categories use the terminal spelling of the callee. A callee named `__init__` need not have come from implicit dispatch. Calling it need not establish the return of a prior initializer. A physically anchored use also needs object identity, current dependencies and the correct receiver binding.

## Checking the analysis

The frozen evaluator's standalone entry point uses `pairs` for the argument list. That would shadow the module used in the paired comparison. The [launcher](../../../scripts/s3/score_s6d23.py) verifies the sources and imports the frozen function instead. It leaves the numerical logic and sealed files unchanged. Its preflight checks the reporting manifest and module identities. It cannot score an incomplete matrix.

The [review package](../../../scripts/s3/s6d23_review/review.py) reads anonymized tables, checks the registration, reconstructs denominators and matched comparisons and derives aggregate results. The collector needs the signed local records. The public checker uses the standard library. Public reconstruction verifies the published aggregates and their algebra. It does not establish the private inputs independently. The registered source, proof search, controls, decisions, execution limits and scoring view stay fixed.

From a repository checkout with Python 3.12 and assertions enabled, the following checks need no private benchmark or provider access.

```bash
python -ISB scripts/s3/check_s6d23.py --source
python -Bm scripts.s3.s6d23_review.examples
python -Bm pytest -q tests/unit/scripts/test_s6d23_*.py
```

The tests require the project's development dependencies. The constructor check uses only redacted tables from the separate experiments. The full matrix replay commands accompany its results. The remaining 48 projects stay sealed pending explicit sign-off.
