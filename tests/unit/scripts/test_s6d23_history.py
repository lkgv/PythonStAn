"""Historical tags and totals must be traceable to the same cells as the matrix."""

import pytest
from scripts.s3.s6d23_review import (
    common as c,
    history,
    history_frames,
    history_tags as tags,
)


def test_history_requires_the_actual_binding_and_activation():
    r = dict.fromkeys((*tags.SITE_KEYS, *tags.HOST_KEYS, *(k for k, _ in tags.LINKS)), 1)
    r.update(instance_form=1, mixed=0, external=0)
    assert tags.statement(r) == "rooted_instance_production"
    assert tags.host(r) == "production_path"
    for key, label in tags.LINKS:
        assert tags.statement(dict(r, **{key: 0})) == label
    assert tags.host(dict(r, root_prod=0)) == "additional_mask_path"
    assert tags.statement(dict(r, line_joint=0)) == "joint_on_other_line"
    assert tags.statement(dict(r, site_joint=0)) == "no_raw_exact_at_statement"
    assert tags.statement(dict(r, joint_witness=0)) == "no_same_id_exact_witness"
    assert tags.statement(dict(r, instance_form=0)) == "class_call_only"


def test_a_pair_can_have_two_best_occurrences():
    base = dict.fromkeys((*tags.SITE_KEYS, *tags.HOST_KEYS, *(k for k, _ in tags.LINKS)), 0)
    base.update(instance_form=1, mixed=0, external=0)
    a = dict(base, ordinal=0, root_prod=1, root=1, pair_exported=1, pair_exact=0, pair_raw=0)
    b = dict(base, ordinal=1, pair_joint=1, line_joint=1)
    expected = dict(host_status="production_path", status="no_raw_exact_at_statement")
    assert tags.labels([a, b]) == tags.labels([b, a]) == expected


def test_reclassification_cannot_preserve_an_aggregate_by_using_a_different_reason():
    row = dict.fromkeys((*tags.SITE_KEYS, *tags.HOST_KEYS, *(k for k, _ in tags.LINKS)), 0)
    row.update(instance_form=1, mixed=0, external=0, pair_exact=0, pair_raw=0, pair_exported=1)
    row.update(uid=15, mode="full", pair_index=1, ordinal=0, historical_directed=1)
    row.update(status=tags.statement(row), host_status=tags.host(row))
    data = dict(events=[row], pairs=[row], status=[])
    for level in ("events", "directed_events", "pairs", "directed_pairs"):
        for uid, mode in (("15", "full"), ("all", "selected")):
            for kind in ("status", "host_status"):
                data["status"].append(
                    dict(
                        level=level, uid=uid, mode=mode, classification=kind, status=row[kind], n=1
                    )
                )
    tags.verify(data)
    data["status"][5]["status"] = "no_matching_instance"
    with pytest.raises(ValueError):
        tags.verify(data)


def test_contrasts_preserve_gross_gains_and_losses():
    rows, pairs = [], {}
    for m, u, arm in c.KEYS:
        if arm == "L":
            continue
        r = dict(mode=m, uid=u, arm="L", reference=arm)
        for metric in ("exported", "exact", "raw", "joint"):
            r[metric + "_gained"] = r[metric + "_lost"] = 3
            pairs[m, u, "L", arm, metric] = dict(gain=3, loss=3)
        rows.append(r)
    history.pair_replay(dict(contrasts=rows), dict(pairs=pairs))
    rows[4].update(joint_gained=4, joint_lost=4)
    with pytest.raises(AssertionError):
        history.pair_replay(dict(contrasts=rows), dict(pairs=pairs))


def test_even_a_real_duplicate_does_not_create_two_restorations():
    head = dict(uid="40", mode="full", arm="L")
    idx = history_frames.key(head)
    summary = dict(
        duplicate_sites=1,
        nested_sites=0,
        overlap_sites=0,
        duplicate_restored=1,
        nested_restored=0,
        nested_removed=0,
        journal_mono=0,
        visible_mono=1,
        direct_mono=1,
        schema="visible",
        recorded_mono=1,
        closed=1,
        calls=1,
        joint_hits=0,
        exact_hits=0,
        raw_hits=0,
    )
    traces = dict(inventory="test", frame="a" * 64)
    operation = dict(
        head,
        stmt=10,
        duplicate=1,
        nested=0,
        duplicate_restored=1,
        nested_restored=0,
        journal_mono=0,
        visible_mono=1,
        direct_mono=1,
        anchor=1,
        closed=1,
        ports=0,
    )
    operations = {k: str(v) for k, v in operation.items()}
    totals = {k: str(v) for k, v in summary.items()}
    data = dict(operations=[operations], contrasts=[])
    args = (data, {idx: totals}, {idx: traces, (*idx[:2], "B"): traces}, dict(pilot=False))
    history_frames.operations(*args)
    data["operations"].append(dict(operations))
    with pytest.raises(AssertionError):
        history_frames.operations(*args)
