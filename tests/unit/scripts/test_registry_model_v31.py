"""Keep strict scoring separate from the optional normalization of repeated field sets."""

from __future__ import annotations

import pytest
from scripts.v31.native_report import fingerprint
from scripts.v31.registry_model import collapse, field_match
from scripts.v31.registry_source import consume, prove
from scripts.v31.replay_registry_model import disposition

from pythonstan.frontend.semantic_index_v31 import Lens


def index_at(tmp_path, body):
    (tmp_path / "module.py").write_text(
        "def example(flag):\n    " + body.replace("\n", "\n    ") + "\n"
    )
    return Lens(tmp_path)


def measurements(index, proof, choices):
    revised = collapse(choices)
    return dict(
        choices=len(choices),
        merged=revised != choices,
        **field_match(choices, proof),
        primary=consume(index, "module.example", choices),
        recheck=consume(index, "module.example", revised),
    )


def variants(rows):
    return [dict(when=[t], fields=rows) for t in ("2.2.3.4+", "2.2.3.4-")]


def test_identical_fields_are_only_a_new_proposal(tmp_path):
    lens = index_at(tmp_path, "return {'a': 1, 'b': f()}")
    ref = prove(lens, "module.example")
    choices = variants(ref["cases"][0]["fields"])
    trial = measurements(lens, ref, choices)
    disposition(trial, ref)
    assert trial["merged"]
    assert trial["primary"]["admitted"] == []
    assert trial["recheck"]["admitted"] == [0]
    assert trial["primary"]["plain"] != trial["recheck"]["plain"]
    with pytest.raises(AssertionError):
        disposition(dict(trial, primary=trial["recheck"]), ref)


def test_same_wrong_fields_cannot_close_a_query(tmp_path):
    lens = index_at(tmp_path, "return {'a': 1, 'b': f()}")
    ref = prove(lens, "module.example")
    trial = measurements(lens, ref, variants([["a", "1.0.1.3"]]))
    disposition(trial, ref)
    assert trial["merged"] and not trial["recheck"]["admitted"]


def test_duplicate_terms_cannot_change_the_checker(tmp_path):
    lens = index_at(tmp_path, "d={'x':0}\nif flag:\n    d['y']=1\nreturn d")
    ref = prove(lens, "module.example")
    choices = ref["cases"]
    trial = measurements(lens, ref, choices)
    disposition(trial, ref)
    assert trial["primary"]["admitted"] == [0, 1] and not trial["merged"]
    duplicate = measurements(lens, ref, [choices[0], choices[0]])
    disposition(duplicate, ref)
    assert not duplicate["merged"] and not duplicate["primary"]["admitted"]


def test_checked_field_digest_is_bound_to_the_admitted_path(tmp_path):
    lens = index_at(tmp_path, "return {'f': factory()}")
    ref = prove(lens, "module.example")
    trial = measurements(lens, ref, ref["cases"])
    disposition(trial, ref)
    with pytest.raises(AssertionError):
        disposition(dict(trial, field_hashes=[fingerprint(["altered"])]), ref)


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{}],
        [{}, {}],
        [dict(when=[], fields=[])] * 2,
        [dict(when=[str(n)], fields=[]) for n in range(17)],
    ],
)
def test_retain_an_invalid_or_incomplete_response(rows):
    assert collapse(rows) == rows
