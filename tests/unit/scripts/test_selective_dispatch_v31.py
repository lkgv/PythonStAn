"""A shielded request cannot affect the linked source adapter. Singletons can."""

from types import SimpleNamespace

import pytest
from scripts.v31.dispatch_measure import snapshot
from scripts.v31.dispatch_scores import counts
from scripts.v31.replay_dispatch import equivalence
from scripts.v31.selective_dispatch import Scheduled, action, digest, priority


class Lookup:
    def __init__(self):
        self.prompts = []
        self.inquiries = []

    def prompt(self, ticket, order, tool):
        self.prompts.append(ticket.ident)
        return [dict(role="user", content=ticket.ident + order + str(tool))]

    def allowed(self, ticket):
        self.inquiries.append(ticket.ident)
        return (*ticket.choices, *ticket.extras)

    def choose(self, ticket, answer, enabled):
        return (answer if answer in self.allowed(ticket) else None, "test")


def ticket(key, line, allowed=("one",), extras=(), score=5):
    return SimpleNamespace(
        ident=key,
        site=SimpleNamespace(location=("caller", line)),
        choices=allowed,
        extras=extras,
        weights=(score,),
    )


def schedule():
    tickets = [
        ticket("closed", 1),
        ticket("sibling", 1, ("one", "two")),
        ticket("multi", 2, ("one", "two")),
        ticket("only", 3),
        ticket("more", 4, extras=("extra",)),
    ]
    return Scheduled(23, Lookup(), tuple(tickets), frozenset({("caller", 1)}))


def test_rejects_before_prompt_and_tool_work():
    plan = schedule()
    jobs = plan.requests()
    assert len(jobs) == 3 and plan.chooser.prompts == ["multi", "only", "more"]
    assert plan.chooser.inquiries == []


def test_protect_line_including_a_sibling_expression():
    plan = schedule()
    assert len(plan.requests("original")) == 5
    assert [t.ident for t, barrier, _ in plan.routing("shield") if barrier] == ["closed", "sibling"]


@pytest.mark.parametrize("policy", ["singleton", "abstain"])
def test_singletons_include_exposed_off_menu_choices(policy):
    plan = schedule()
    jobs = plan.requests(policy)
    assert len(jobs) == 2
    assert plan.chooser.prompts == ["multi", "more"]
    assert plan.chooser.inquiries == ["multi", "only", "more"]


def test_no_provider_for_static():
    plan = schedule()
    assert plan.requests("static") == [] and len(plan.decode([], "static")) == 3
    assert not plan.chooser.prompts and not plan.chooser.inquiries


def test_response_matching_and_abstention():
    plan = schedule()
    replies = [
        dict(request_sha256=digest(job), content=s, status="ok")
        for job, s in zip(plan.requests(), ["two", "", "extra"], strict=True)
    ]
    result = plan.decode(reversed(replies))
    assert [name for _, name, _ in result] == ["two", "extra"]
    assert not any(flag for _, _, flag in result)
    replies[0]["status"] = "truncated"
    assert [x[1] for x in plan.decode(replies)] == ["extra"]


@pytest.mark.parametrize("fault", ["missing", "repeated", "extra"])
def test_no_unmatched_answers(fault):
    plan = schedule()
    replies = [dict(request_sha256=digest(q), content="", status="ok") for q in plan.requests()]
    if fault == "missing":
        replies.pop()
    elif fault == "repeated":
        replies.append(replies[0])
    else:
        replies.append(dict(request_sha256="x", content="", status="ok"))
    with pytest.raises(ValueError):
        plan.decode(replies)


def test_same_static_schedule_with_ties():
    tickets = [ticket("a", 1, score=90), ticket("b", 3, score=100), ticket("c", 2, ("x", "y"))]
    assert [x.ident for x in sorted(tickets, key=priority)] == ["c", "a", "b"]


@pytest.mark.parametrize(
    ("mode", "protected", "n"),
    [("typo", False, 1), ("original", 1, 1), ("singleton", False, True), ("shield", False, 0)],
)
def test_unknown_requests_fail(mode, protected, n):
    with pytest.raises(ValueError):
        action(mode, protected, n)


def test_masked_matches_are_reported_but_never_count_as_choices():
    row = dict(model="f", model_hit=1, protected=True, allowed=["f"])
    line = dict(truth={"f"}, supported={"f"})
    summary = counts(row, line, "f")
    assert summary["suppressed_lines"] == 1 and summary["lines"] == summary["selected"] == 0


def test_adapter_signatures_include_the_span_not_just_the_target():
    def build(pos):
        at = ("a", 1, 5, 1, pos)
        return SimpleNamespace(
            choices=None,
            legacy_aliases=False,
            lookup={at: "b"},
            method_sites={at},
            fallback=True,
            binding="coarse",
            limit=200,
        )

    first, second = map(lambda n: snapshot(build(n)), (10, 11))
    assert first["lookup"] != second["lookup"] and first["methods"] != second["methods"]


def test_mismatched_input_tables_rejected():
    table = {p: dict(bindings={}) for p in ("original", "shield", "singleton", "abstain", "static")}
    table["shield"]["bindings"] = {"coarse": "inconsistent"}
    with pytest.raises(AssertionError):
        equivalence(table)


@pytest.mark.parametrize("tag,remaining", [("Exact", 1), ("HeuristicSeed", 2)])
def test_source_to_native_injector_with_real_gate(tmp_path, tag, remaining):
    from scripts.v31.selective_dispatch import prepare

    (tmp_path / "m.py").write_text(
        "class A:\n    def pick(self): return 1\n"
        "class B:\n    def pick(self): return 2\n"
        "def source(x):\n    return x.pick()\n"
        "def another(x):\n    return x.pick()\n"
    )
    graph = [("m:source", "m:other", 6, tag)]
    plan = prepare(41, tmp_path, iter(graph))
    assert len(plan.tickets) == 2 and len(plan.requests()) == remaining

    def inject(policy):
        replies = [
            dict(request_sha256=digest(task), status="ok", content='{"target":"m.B.pick"}')
            for task in plan.requests(policy)
        ]
        return plan.adapter(replies, policy)

    old, new = inject("original"), inject("shield")
    assert snapshot(old) == snapshot(new)
    assert len(old.lookup) == len(new.lookup) == remaining
    assert old.stats["consulted"] == 2 and new.stats["consulted"] == remaining
    assert all(v == "m:B.pick" for v in new.lookup.values())
