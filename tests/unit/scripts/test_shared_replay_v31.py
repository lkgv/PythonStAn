"""Public replay is fail-fast, label-free and never accepts a path or record flag."""

import sys
from pathlib import Path

import pytest
from scripts.v31 import replay_all as replay


def context(monkeypatch):
    for key in (
        "DEEPSEEK_API_KEY",
        "DEPESEEK_API_KEY",
        "GEMINI_API_KEY",
        "PYTHONSTAN_LLM_API_KEY",
        "PYTHONSTAN_LLM_ENDPOINT",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PYTHONHASHSEED", "0")
    monkeypatch.setenv("PYXIS_MAX_API_BUDGET_USD", "0")
    monkeypatch.setattr(sys, "addaudithook", lambda fn: None)


def test_integrity_of_registered_paths():
    assert len(set(replay.CHECKS)) == len(replay.CHECKS) >= 43
    for row in replay.CHECKS:
        name, *args = row.split()
        assert name.isidentifier()
        assert set(args) <= {"global", "local", "native", "method", "matched"}
        assert Path(replay.__file__).with_name(name + ".py").is_file()


@pytest.mark.parametrize(
    "argument", ("record", "../run", "replay_micro --record", "", "arbitrary.py")
)
def test_denies_unregistered_cli(argument, monkeypatch):
    context(monkeypatch)
    with pytest.raises(ValueError):
        replay.run(["--one", argument])
    with pytest.raises(ValueError):
        replay.run_case(argument)


def test_argv_is_set_and_restored_even_on_assertion_failure(monkeypatch):
    start = sys.argv

    def case(path, run_name):
        assert run_name == "__main__"
        assert sys.argv == [str(path), "global"]
        assert Path(path).name == "replay_anchor.py"
        raise AssertionError("bad evidence")

    monkeypatch.setattr(replay.runpy, "run_path", case)
    with pytest.raises(AssertionError, match="bad evidence"):
        replay.run_case("replay_anchor global")
    assert sys.argv is start


def test_all_matches_listing_and_isolated(monkeypatch, capsys):
    context(monkeypatch)
    seen = []
    monkeypatch.setattr(replay, "run_case", seen.append)
    replay.run(["--list"])
    assert not seen
    lines = capsys.readouterr().out.splitlines()
    replay.run([])
    assert seen == lines and lines == list(replay.CHECKS)
    seen.clear()
    for name in lines:
        replay.run(["--one", name])
    assert seen == lines


def test_early_failure_stops_the_campaign(monkeypatch):
    context(monkeypatch)
    seen = []

    def fail(name):
        seen.append(name)
        raise SystemExit(9)

    monkeypatch.setattr(replay, "run_case", fail)
    with pytest.raises(SystemExit) as ex:
        replay.run([])
    assert ex.value.code == 9 and seen == [replay.CHECKS[0]]


@pytest.mark.parametrize(
    "entry",
    (
        "PYTHONSTAN_LLM_ENDPOINT",
        "DEPESEEK_API_KEY",
        "GEMINI_API_KEY",
        "DEEPSEEK_API_KEY",
        "PYTHONSTAN_LLM_API_KEY",
        "PYXIS_MAX_API_BUDGET_USD",
        "PYTHONHASHSEED",
    ),
)
def test_environment_is_fail_closed(entry, monkeypatch):
    context(monkeypatch)
    monkeypatch.setenv(entry, "1")
    with pytest.raises(RuntimeError):
        replay.run(["--list"])


@pytest.mark.parametrize(
    "event", ("socket.connect", "socket.sendto", "socket.bind", "socket.getaddrinfo")
)
def test_detect_unexpected_network_activity(event):
    replay.offline("other.event", ())
    with pytest.raises(RuntimeError):
        replay.offline(event, ())
