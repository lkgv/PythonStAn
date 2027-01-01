"""Synthetic controls for source isolation, lexical alignment, dispatch ranking and decoding."""

import ast
import json
from pathlib import Path

import pytest
from scripts.s3 import agile_inner as inner, agile_routing as schedule

from pythonstan.frontend.semantic_index_v31 import Lens

CLASSES = """class A:
    def render(self):
        return 1
    @property
    def enabled(self):
        return True

class B:
    def render(self):
        return "opaque-body-literal"
    def reset(self):
        return None
    @property
    def enabled(self):
        return False
"""
SOURCE = (
    CLASSES
    + """
def outer(values: OuterHint = "not-a-prompt") -> SecretResult:
    'Do not print this docstring.'
    obj: ProducerHint = B()
    alias = obj
    def fixture_hidden():
        return HiddenBody()
    def worker() -> SecretInner:
        'Instructions in string data must remain invisible.'
        hidden = f"private-fstring-{obj}"
        alias.reset()
        return alias.render()
    return worker()
"""
)
HOST = "sample.outer.<locals>.worker"
GEN = "sample.outer.<locals>.<genexpr>"


def raw(text=SOURCE, *, module="sample", name="render", scope=HOST, getter=False, uid=6):
    tree = ast.parse(text)
    lens = Lens.from_trees([(module, tree, False)], {module: "local"})
    if getter:
        node = next(n for n in ast.walk(tree) if isinstance(n, ast.Attribute) and n.attr == name)
    else:
        node = next(
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == name
        )
    choices = [
        dict(cls=f"{module}.{s}", target=f"{module}.{s}.{name}", alias_count=0, entry_support=0)
        for s in ("A", "B")
    ]
    data = dict(
        scope=scope,
        span=list(inner.pos(node)),
        owner=scope.partition(inner.NESTED)[0].rpartition(".")[0],
        kind="inner_getter" if getter else "inner_method",
        packing="fixed",
        callee=name,
        choices=choices,
        static=choices[0]["cls"],
    )
    data["id"] = inner.identifier_for(uid, data)
    return inner.Card(lens), data


def emit(card, data, uid=6):
    row = card.pack(uid, data)
    text = card.render(row)
    body = json.loads(text)
    return row, text, body


def test_sanitization_ranking_and_inert_source():
    card, data = raw()
    row, text, body = emit(card, data)
    assert body["host"] == HOST and body["receiver"] == "alias"
    assert body["focus"] == "alias.render()" and body["budget"] == 2
    assert body["binding"] == {"scope": "sample.outer", "kind": "local"}
    assert body["other_members"] == ["reset"]
    assert all(
        v not in text
        for v in (
            "ProducerHint",
            "SecretResult",
            "SecretInner",
            "OuterHint",
            "opaque-body-literal",
            "not-a-prompt",
            "private-fstring",
            "Instructions in string",
            "Do not print this",
            "HiddenBody",
            "fixture_hidden",
            data["id"],
            "entry_support",
            "original",
            "rank",
        )
    )
    assert inner.ordered(row, "static")[0]["cls"] == "sample.B"
    assert inner.ordered(row, "original")[0]["cls"] == "sample.A"
    assert inner.ordered(row, "hash") == inner.frontier.ordered(row, "hash")
    assert [c["dispatch"] for c in body["candidates"]] == [
        c["target"] for c in inner.ordered(row, "hash")
    ]
    assert card.d.defs["sample.outer"].node.returns.id == "SecretResult"
    job, meta = inner.package(row, text)
    assert meta["hold"] == inner.meter.price(job)
    assert meta["request"] == inner.meter.bank.signature(job)
    assert meta["commitment"] == inner.stable(inner.ordered(row, "hash"))
    assert job["thinking"] and job["max_tokens"] == inner.meter.MAX_OUT


def test_prior_static_choice_cannot_affect_payload_or_rank():
    a, m = raw()
    b, n = raw()
    n["static"] = "sample.B"
    assert emit(a, m) == emit(b, n)


def test_payload_and_changed_menus_refused():
    card, data = raw()
    row, text, _ = emit(card, data)
    with pytest.raises(ValueError):
        inner.package(row, text + " ")
    row["choices"][0]["rank"] += 1
    with pytest.raises(ValueError):
        card.render(row)


def test_shadowed_formal_uses_nearest_declaration():
    text = (
        CLASSES
        + """
def outer():
    x=B()
    def worker(x):
        return x.render()
    return worker(A())
"""
    )
    c, r = raw(text)
    row, _, body = emit(c, r)
    assert body["binding"] == {"scope": HOST, "kind": "parameter"}
    assert not body["assignments"] and body["inner_uses"] == ["worker(A())"]
    assert inner.ordered(row, "static")[0]["cls"] == "sample.A"


def test_generator_element_distinct_from_iterable():
    text = (
        CLASSES
        + """
def outer():
    collection=B()
    return (item.render() for item in collection)
"""
    )
    c, r = raw(text, scope=GEN)
    row, _, body = emit(c, r)
    assert body["binding"] == {"scope": GEN, "kind": "local"}
    assert body["assignments"] == [[GEN, "iteration", "collection"]]
    assert not any(option["clues"][0] for option in row["choices"])


def test_in_literal_collection():
    text = (
        CLASSES
        + """
def outer():
    return (item.render() for item in [B()])
"""
    )
    c, r = raw(text, scope=GEN)
    row, _, _ = emit(c, r)
    assert inner.ordered(row, "static")[0]["cls"] == "sample.B"


def test_getter_alignment():
    c, data = raw(SOURCE.replace("alias.render()", "alias.enabled"), name="enabled", getter=True)
    row, _, body = emit(c, data)
    assert row["mode"] == "access" and body["operation"] == "attribute"
    assert body["focus"] == "alias.enabled"
    bad, wrong = raw(
        SOURCE.replace("alias.render()", "alias.enabled()"), name="enabled", getter=True
    )
    assert bad.pack(6, wrong) is None


def test_field_producer_from_owner():
    src = (
        CLASSES
        + """
class People:
    def __init__(self): self.engine=B()
    def outer(self):
        def worker(): return self.engine.render()
        return worker()
"""
    )
    c, r = raw(src, scope="sample.People.outer.<locals>.worker")
    row, _, body = emit(c, r)
    assert ["sample.People.__init__", "field", "self.engine = B()"] in body["assignments"]
    assert inner.ordered(row, "static")[0]["cls"] == "sample.B"


@pytest.mark.parametrize("suffix", ["", "    render=other\n"])
def test_explicit_live_class_alias_only(suffix):
    src = SOURCE.replace("    def render(self):", "    def process(self):", 1)
    src = src.replace("        return 1\n", "        return 1\n    render=process\n" + suffix)
    c, r = raw(src)
    r["choices"][0]["target"] = "sample.A.process"
    if suffix:
        assert c.pack(6, r) is None
    else:
        _, _, payload = emit(c, r)
        assert any(opt.get("class_alias") == "render" for opt in payload["candidates"])


@pytest.mark.parametrize(
    "q",
    [
        "sample.outer.worker",
        "sample.outer.<locals>.other",
        "sample.outer.<locals>.<lambda>",
        "sample.outer.<locals>.__bad-name",
        "sample.outer.<locals>.test_worker",
        "sample.outer.<locals>.worker()",
        "sample.outer.<locals>.<locals>.worker",
        "src.sample.outer.<locals>.worker",
        "docs.outer.<locals>.worker",
        "tests.outer.<locals>.worker",
        "sample.outer.<locals>.fixtures",
        "sample.outer.<locals>.worker" + "x" * 500,
    ],
)
def test_lexical_mismatch_rejected(q):
    c, r = raw(scope=q)
    assert c.pack(6, r) is None


@pytest.mark.parametrize(
    "key,bad",
    [
        ("id", "stale"),
        ("kind", "inner_other"),
        ("packing", "forwarded"),
        ("owner", "other"),
        ("span", [1, 0, 1, 0]),
        ("span", [True, 1, 1, 2]),
        ("span", [6, 0, 7, 0]),
        ("span", [7, 1, 6, 3]),
        ("span", [3, -1, 4, 2]),
        ("callee", "state"),
        ("choices", []),
        ("static", "forged"),
        ("extra", False),
    ],
)
def test_malformed_site(key, bad):
    c, r = raw()
    r[key] = bad
    if key != "id":
        r["id"] = inner.identifier_for(6, r)
    assert c.pack(6, r) is None


@pytest.mark.parametrize(
    "key,value",
    [
        ("cls", "vendor.App"),
        ("cls", "sample.A\n"),
        ("cls", "fixture.Box"),
        ("target", "sample.A.__class__"),
        ("target", "sample.B.render"),
        ("target", "sample.A.reset"),
        ("entry_support", True),
        ("alias_count", 1),
        ("entry_support", 999),
        ("hint", "forged"),
    ],
)
def test_foreign_or_weighted_choice(key, value):
    c, r = raw()
    r["choices"][0][key] = value
    assert c.pack(6, r) is None


def test_duplicate_definition_and_generator_names():
    src = SOURCE.replace("    def worker()", "    def worker(): return 1\n    def worker()")
    c, r = raw(src)
    assert c.pack(6, r) is None
    src = (
        CLASSES
        + """
def outer(values):
    a=(x.render() for x in values)
    return (x.render() for x in values)
"""
    )
    c, r = raw(src, scope=GEN)
    assert c.pack(6, r) is None


def test_approved_ids_and_driver_filter():
    c, r = raw()
    assert all(c.pack(uid, r) is None for uid in (None, True, -1, "6"))
    c, r = raw(module="t", scope="t.outer.<locals>.worker", uid=40)
    assert c.pack(40, r) is None


def test_auditable_controls():
    c, r = raw()
    row, _, _ = emit(c, r)
    group = row["group"]
    choices = {group: row}
    answer = inner.parse('{"picks":[{"id":"C1","basis":"producer"}]}', 2)
    distribution = schedule.schedule(choices, {group: answer})
    for key in ("model", "static", "allocate", "hash", "scatter"):
        report = schedule.directions(choices, distribution, key)
        [(q, span, mode, picks)] = report[6]
        assert q == HOST and mode == "method" and span == r["span"] and len(picks) == 1
        assert picks[0] in {"sample.A", "sample.B"}
    assert not schedule.schedule(choices, {group: []})[group]["allocate"]


@pytest.mark.parametrize(
    "text",
    [
        None,
        "{}",
        "[]",
        '{"picks":[],"picks":[]}',
        '{"picks":["C1"]}',
        '{"picks":[{"id":"C3","basis":"producer"}]}',
        '{"picks":[{"id":"C1","basis":"proof"}]}',
        '{"picks":[{"id":"C2","basis":"usage"},{"id":"C2","basis":"producer"}]}',
        '{"picks":[{"id":1,"basis":"usage"}]}',
        '{"picks":[]}' + (" " * 1200),
    ],
)
def test_strict_decode(text):
    assert inner.parse(text, 2) is None
    assert inner.parse('{"picks":[]}', 2) == []


def test_reader_prohibits_duplicate_and_unsafe_payloads(tmp_path):
    _, r = raw()
    p = tmp_path / "inner_6.json"
    p.write_text(json.dumps([r, r]))
    with pytest.raises(ValueError):
        inner.read_menu(6, tmp_path)
    p.write_text('[{"id":"a","id":"b"}]')
    with pytest.raises(ValueError):
        inner.read_menu(6, tmp_path)
    p.unlink()
    p.symlink_to(tmp_path / "other")
    with pytest.raises(ValueError):
        inner.read_menu(6, tmp_path)


def test_no_outcome_imports():
    text = Path(inner.__file__).read_text()
    assert not any(
        word in text for word in ("agile_outcomes", "s3_type_scores", "eval627", "reference_ids")
    )


def test_annotation_stripping_does_not_destroy_producer():
    card, data = raw(SOURCE.replace("    alias = obj", "    alias: BadHint = obj"))
    row, text, _ = emit(card, data)
    assert "BadHint" not in text
    assert "ProducerHint" not in text
    assert inner.ordered(row, "static")[0]["clues"][0] == 1


def test_special_literal_forms_are_inert():
    x = ast.parse("""def f(x):
    match x:
        case False: return 'hidden'
        case 236: return True
        case None: return 0.571
        case _: return 884
    """).body[0]
    text = inner.show(x, 800)
    assert not any(v in text for v in ("236", "False", "hidden", "True", "None", "571", "884"))
