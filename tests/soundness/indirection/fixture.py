"""Synthetic module parser. Parse isolated files without running them."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core import orchestrator as core
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.witness_world_v31 import World


def world(source, modules=None):
    with TemporaryDirectory() as temp:
        root = Path(temp)
        for name, text in {"app.py": source, **(modules or {})}.items():
            p = root / name
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_text(text)
        metrics = core._Telemetry(
            core.tm.InMemoryTelemetryRecorder(), core.tm.InMemoryTelemetryRecorder()
        )
        s, _, _, residuals = core._frontend(str(root.resolve()), metrics)
        units = {k: s.sym_index.get_scope_unit(k) for k in s.sym_index.scope_ids_in_project()}
        assert not residuals
        trees = [
            (u.module_qualname, s.module_trees[i], u.file_path.endswith("/__init__.py"))
            for i, u in units.items()
            if i in s.module_trees and u.kind.name == "MODULE"
        ]
        lens = Lens.from_trees(
            trees,
            {
                u.module_qualname: sha256(Path(u.file_path).read_bytes()).hexdigest()
                for u in units.values()
                if u.kind.name == "MODULE"
            },
        )
        return World(lens, units, s.residual_ports)


EXAMPLE = """from importlib import import_module as imp
class A:
    def __init__(self, x): self.x = x
    def go(self): return self.x
T={'a': A}
def register(key):
    def deco(cls):
        T[key]=cls
        return cls
    return deco

@register('b')
class B(A):
    pass

class Holder:
    table={ 'A': A }
    def run(self, key, x):
        cls=self.table.get(key)
        obj=cls(x)
        return obj.go()
def run(key, arg):
    return T[key](arg).go()
def dynamic(arg):
    return getattr(imp('app'), 'A')(arg).go()
"""


def view(w):
    for u in w.units.values():
        print("unit", u.scope_id, u.qualname, u.param_sig)
        for st in u.stmts:
            print(
                st.stmt_id,
                _span(st),
                type(st).__name__,
                repr(st).split("end_col=")[-1].partition("), ")[2],
            )


if __name__ == "__main__":
    view(world(EXAMPLE))
