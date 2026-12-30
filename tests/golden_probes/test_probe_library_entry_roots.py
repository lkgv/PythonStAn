"""Verify external roots of a library whose entry points have no call sites."""

from pathlib import Path
from runpy import run_path

from pythonstan.frontend.entry_discovery import discover_entry_roots
from pythonstan.tcb_core.options import EntryPointDiscoveryMode as Mode
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator


def test_pickle_like_library_discovers_only_its_public_external_entries(tmp_path: Path) -> None:
    path = tmp_path / "store.py"
    path.write_text(
        "class KVStore:\n"
        "    def __init__(self): self.data = {}\n"
        "    def set(self, key, value):\n"
        "        self.data[key] = value\n"
        "        self._save()\n"
        "    def fetch(self, key): return self.data[key]\n"
        "    def _save(self): self.saved = True\n",
        encoding="utf-8",
    )
    native = run_path(str(path))["KVStore"]()
    native.set("driver", 59)
    assert native.fetch("driver") == 59 and native.saved

    session = DemandDrivenOrchestrator().run_project(str(tmp_path), enable_local_refine=False)
    results = {
        mode: {
            session.intern.get_atom(row.target_atom).qualname: row
            for row in discover_entry_roots(mode, session.sym_index, session.intern)
        }
        for mode in Mode
    }
    assert set(results[Mode.MODULE_TOP_ONLY]) == {"store"}
    public = results[Mode.PUBLIC_API_AND_MAIN]
    assert public == results[Mode.FRAMEWORK_AWARE_ROOTS]
    assert set(public) == {
        "store",
        "store.KVStore",
        "store.KVStore.__init__",
        "store.KVStore.fetch",
        "store.KVStore.set",
    }
    assert public["store.KVStore.set"].external_parameters == ("self", "key", "value")
    assert all(root.open_caller for name, root in public.items() if name != "store")
    assert "store.KVStore._save" not in public
