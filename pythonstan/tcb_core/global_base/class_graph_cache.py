"""A solver-local memo of base graphs, guarded by all base and decorator inputs."""
from __future__ import annotations

from typing import TYPE_CHECKING

from pythonstan.frontend.symbol_index import ProjectSymbolIndex
from pythonstan.tcb_core.lattice.intern_table import AtomId, SlotId
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal

if TYPE_CHECKING:
    from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver

_Graph = dict[AtomId, tuple[AtomId, ...]]
_Inputs = tuple[SlotId, ...]
_Guards = tuple[ProductLatticeVal, ...]


class ClassGraphs:
    """No decisions about live class members, hooks or descriptors are cached."""

    def __init__(self) -> None:
        self.revision: int | None = None
        self.saved: dict[AtomId, tuple[_Graph, _Inputs, _Guards]] = {}

    def read(self, solver: IncrementalPointsToSolver, cls: AtomId) -> tuple[_Graph, _Inputs]:
        symbols = solver._sym_index
        if type(symbols) is not ProjectSymbolIndex:
            return solver._build_class_graph(cls)
        if self.revision != symbols.source_revision:
            self.revision = symbols.source_revision
            self.saved.clear()
        if cls in self.saved:
            graph, sources, values = self.saved[cls]
            if all(solver._slot(s) is v for s, v in zip(sources, values, strict=True)):
                return dict(graph), sources
            del self.saved[cls]
        graph, sources = solver._build_class_graph(cls)
        # Both failures and successful resolutions depend on the same prefix
        # of base and decorator slots consulted by _build_class_graph.
        self.saved[cls] = dict(graph), sources, tuple(solver._slot(s) for s in sources)
        return graph, sources
