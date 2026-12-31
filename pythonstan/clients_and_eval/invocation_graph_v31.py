"""Export one invocation as an explicit, additive supplement to the ordinary graph."""
from __future__ import annotations

from dataclasses import dataclass, replace

from pythonstan.clients_and_eval.call_graph_client import CallGraphClient, NormalizedCallEdge
from pythonstan.tcb_core.gates.invocation_trace_v31 import current
from pythonstan.tcb_core.gates.invocation_v31 import invocation_storage
from pythonstan.tcb_core.global_base.invocation_storage_v31 import InvocationStorage
from pythonstan.tcb_core.orchestrator import SessionOutput


@dataclass(frozen=True, slots=True)
class InvocationExport:
    native: InvocationStorage
    ordinary: frozenset[NormalizedCallEdge]
    evidence: frozenset[NormalizedCallEdge]

    @property
    def edges(self) -> frozenset[NormalizedCallEdge]:
        return self.ordinary | self.evidence


def _normalized(output, fact):
    target = output.sym_index.get_scope_unit(fact.target)
    module = target.module_qualname
    qualified = module + ":" + target.qualname.removeprefix(module + ".")
    return replace(fact.edge, callee_qualname=qualified)


def invocation_graph(
    output: SessionOutput, module: str, entry: str, *, fuel: int = 4096
) -> InvocationExport:
    """Require a fresh no-argument invocation with ordinary imports and standard builtins."""
    def extract(out):
        base = CallGraphClient().extract_call_graph(out, current=True)
        native = invocation_storage(output, module, entry, fuel=fuel)
        extra = frozenset(_normalized(out, fact) for fact in native.facts)
        return InvocationExport(native, base, extra)

    result = output.read_current(extract)
    receipt = result.native.certificate
    if receipt is not None and not current(output, receipt):
        withdrawn = InvocationStorage(None, result.native.revision, (), "input changed")
        result = InvocationExport(withdrawn, result.ordinary, frozenset())
    if output.pt_solver.settled_publication() is not result.native.revision:
        raise ValueError("Graph changed while reading an invocation")
    return result
