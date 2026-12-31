"""Validate an invocation against a current publication before releasing records."""
from __future__ import annotations

from pythonstan.tcb_core.gates import invocation_trace_v31 as trace
from pythonstan.tcb_core.gates.finite_domain_v31 import Unknown, require
from pythonstan.tcb_core.gates.finite_extended_v31 import Invocation
from pythonstan.tcb_core.global_base.invocation_storage_v31 import InvocationStorage, locate


def _read(out, original, module, entry, fuel):
    solver = out.pt_solver
    revision = solver.settled_publication()
    require(revision is not None, "unsettled publication")
    try:
        require(out._publication is original and revision is original.revision, "retired revision")
        require(out.sym_index is solver._sym_index and out.intern is solver._intern, "foreign index")
        require(out.tamper_indexer is solver._tamper_indexer, "foreign epoch")
        require(out.tamper_indexer.current_epoch() == original.tamper_epoch, "changed epoch")
        receipt, root, positions = trace.prove(out, module, entry, fuel)
        calls = locate(solver, root, positions)
        require(trace.current(out, receipt), "input changed")
        return InvocationStorage(receipt, revision, calls, None)
    except Unknown as err:
        return InvocationStorage(None, revision, (), str(err))
    except (ValueError, TypeError, ArithmeticError, LookupError, RecursionError, SyntaxError, OSError, AttributeError):
        return InvocationStorage(None, revision, (), "unavailable evidence")


def invocation_storage(out, module: str, entry: str, *, fuel: int = 4096) -> InvocationStorage[Invocation]:
    """Analyze one revision, discarding all facts if any claimed instruction fails to link."""
    original = out._publication
    result = out.read_current(lambda x: _read(x, original, module, entry, fuel))
    if result.certificate is not None and not trace.current(out, result.certificate):
        return InvocationStorage(None, result.revision, (), "input changed")
    require(result.revision is out.pt_solver.settled_publication(), "retired revision")
    return result
