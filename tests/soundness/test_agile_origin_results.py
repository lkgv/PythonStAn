"""Regression checks for the sealed order-perturbation pilot."""

from itertools import combinations

from scripts.s3 import agile_controls as control, agile_outcomes as results, agile_votes as votes


def test_recompute_labels_and_mirror():
    rows, inferred = control.checks()
    assert len(rows) == 48 and len(inferred) == 96
    assert votes.compare(list(inferred.values()))["same_overall"] == 47
    results.summary(False)
    control.run(False)


def test_matched_pairs_and_no_statement_attribution():
    rows, choices = control.checks()
    report = {name: results.candidates(name, rows, choices) for name in results.ARMS}
    primary, covered = report["Primary"]
    assert (primary["choices"], primary["absent"], primary["new_observed"]) == (22, 26, 9)
    assert primary["joint_headroom"] == 13
    assert covered == report["Matched"][1] == report["Mirror"][1]
    assert covered < report["Static"][1] < report["Menu"][1]
    assert not report["Menu"][0]["aligned"]


def test_repeated_pair_uniform_selection():
    def record(names):
        return dict(
            choices=[dict(pairs={k: dict(observed=k == "a", exported=k == "old") for k in names})]
        )

    rows = {
        0: record(["a", "old"]),
        1: record(["a", "b"]),
        2: record(["b", "c"]),
        3: record(["old"]),
    }
    absent = observed = 0
    samples = list(combinations(rows.values(), 2))
    for subset in samples:
        offered = set().union(*(set(r["choices"][0]["pairs"]) for r in subset)) - {"old"}
        absent += len(offered)
        observed += int("a" in offered)
    assert control.expected(rows, 2) == (
        round(absent / len(samples), 6),
        round(observed / len(samples), 6),
    )
