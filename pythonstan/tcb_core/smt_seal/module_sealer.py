"""Evaluate module sealing from global tamper facts and local disproof."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from pythonstan.graph.cfg_model import StmtId
from pythonstan.tcb_core.protocols import TamperIndexView


class SealStatus(Enum):
    """Possible outcomes of the module sealing judgment."""

    UNSEALED = "Unsealed"
    PEP562_GUARDED = "PEP562Guarded"
    SEALED = "Sealed"


@dataclass(frozen=True, slots=True)
class ModuleSealCertificate:
    """Attach a module's sealing status to an epoch and its disproof evidence."""

    module_qualname: str
    status: SealStatus
    tamper_epoch: int
    disproved_local_sites: tuple[StmtId, ...]


def evaluate_stratum2_seal(tamper_stratum1: bool, has_pep562_hook: bool) -> SealStatus:
    """Map the closed tamper and dynamic-hook predicates to a sealing status."""
    if tamper_stratum1:
        return SealStatus.UNSEALED
    if has_pep562_hook:
        return SealStatus.PEP562_GUARDED
    return SealStatus.SEALED


class StratifiedModuleSealer:
    """Use global mutation evidence before attempting a local seal."""

    def evaluate_module(
        self,
        mod_qual: str,
        global_tamper: TamperIndexView,
        slice_included_stmts: frozenset[StmtId],
        locally_disproved_sites: frozenset[StmtId],
    ) -> ModuleSealCertificate:
        """Seal only when all global sites have been disproved in the slice."""
        epoch = global_tamper.current_epoch()
        tampered = global_tamper.has_escaped_globals(
            mod_qual
        ) or global_tamper.has_sys_modules_write(mod_qual)
        disproved: tuple[StmtId, ...] = ()
        if not tampered:
            sites = frozenset(global_tamper.get_dyn_attr_write_sites(mod_qual))
            local_disproof = sites.intersection(slice_included_stmts, locally_disproved_sites)
            tampered = local_disproof != sites
            disproved = tuple(sorted(local_disproof))
        status = evaluate_stratum2_seal(tampered, global_tamper.has_pep562_hook(mod_qual))
        return ModuleSealCertificate(mod_qual, status, epoch, disproved)
