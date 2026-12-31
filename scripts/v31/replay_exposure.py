"""Small native example with two library callbacks and an unchanged positive."""

from pathlib import Path
from tempfile import TemporaryDirectory

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient
from pythonstan.clients_and_eval.library_reachability_v31 import assess_library, library_views
from pythonstan.clients_and_eval.three_valued_reachability_client import ReachabilityVerdict as V
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

EXAMPLE = """class Menu:
    def option(self):
        return 1

    def _debug(self):
        return 2

    def __html__(self):
        return 3


def call():
    def unused_inner():
        return 5
    return 1
"""


def session(folder):
    (folder / "surface.py").write_text(EXAMPLE)
    return DemandDrivenOrchestrator().run_project(str(folder), enable_local_refine=False)


def verify(output):
    pub = output.pt_solver.settled_publication()
    graph = CallGraphClient().extract_call_graph(output, current=True)
    expected = assess_library(output)
    table, surfaces = library_views(output, graph)
    assert pub is not None and pub is output.pt_solver.settled_publication()
    assert graph == CallGraphClient().extract_call_graph(output, current=True)
    assert table["inclusive"] == expected.verdicts
    assert expected.withdrawn == {"surface.Menu.__html__": "public", "surface.Menu._debug": "named"}
    assert expected.original_roots == surfaces["roots"]
    assert expected.additional_roots == frozenset(expected.withdrawn)
    assert table["closed"]["surface.Menu.__html__"] is V.CERTIFIED_UNREACHABLE
    assert table["convention"]["surface.Menu.__html__"] is V.OPEN_GUARDED_UNKNOWN
    assert table["convention"]["surface.Menu._debug"] is V.CERTIFIED_UNREACHABLE
    for name in expected.withdrawn:
        assert expected.verdicts[name] is V.OPEN_GUARDED_UNKNOWN
    for view in table.values():
        assert view["surface.Menu.option"] is V.REACHABLE
        assert view["surface.call.<locals>.unused_inner"] is V.CERTIFIED_UNREACHABLE
    return expected


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Requires assertions")
    with TemporaryDirectory() as root:
        example = verify(session(Path(root)))
    print(
        "Library mode withdrew",
        len(example.withdrawn),
        "negative verdicts under broader entry assumptions",
    )
