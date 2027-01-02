"""Non-production experiment solvers for the split and one-layer comparisons.

Never imported by the analyzer. The historical one-layer ablation erases
provenance and is unsound by construction. Its private solver is suitable
only for measuring that ablation in a dedicated process.
"""

from __future__ import annotations

from scripts.s3.coupled9.trialdriver.signatures import atom, digest, inventory

from pythonstan.tcb_core import orchestrator as native
from pythonstan.tcb_core.global_base.context_selector import ContextSelector
from pythonstan.tcb_core.global_base.incremental_solver import IncrementalPointsToSolver
from pythonstan.tcb_core.global_base.provenance_contexts import ProvenanceFrames
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value


class Admissions:
    """Only requests that reached the native open proposal operation count."""

    def __init__(self, owner):
        self.owner = owner
        self.attempts = []
        self.admitted = []
        self.before = {}
        self.started = False
        self.finished = False

    @property
    def merged(self):
        return type(self.owner) is _OneLayerStudy

    def receipt(self, output):
        s = output.pt_solver
        if s is not self.owner:
            raise ValueError("unrelated analysis session")
        if self.started and not self.finished:
            raise ValueError("incomplete proposal boundary")
        final = inventory(s)
        if self.merged:
            if not self.finished or not s._projected:
                raise ValueError("one-layer trial did not reach its boundary")
            if any(final[k] for k in ("heuristic", "unresolved", "speculative")):
                raise ValueError("incomplete one-layer reconstruction")
        return dict(
            merged=self.merged,
            attempts=len(self.attempts),
            inserted=len(self.admitted),
            incoming=digest(self.attempts),
            support=digest(self.admitted),
            before=self.before,
            final=final,
        )


class _SplitStudy(IncrementalPointsToSolver):
    """Native split solver with session-local observation of seed decisions."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.admissions = Admissions(self)
        self._captured = None

    def add_open_proposal(self, slot, hint, first_formal=None):
        # Never change the tag, the destination or the native first-formal check.
        if self._captured is None:
            return super().add_open_proposal(slot, hint, first_formal)
        key = self._intern.get_slot(slot)
        tag = (
            key.kind.value,
            key.owner_id,
            key.key_label,
            [atom(self, i) for i in sorted(hint.v_heur)],
        )
        self.admissions.attempts.append(tag)
        applied = super().add_open_proposal(slot, hint, first_formal)
        if applied:
            self.admissions.admitted.append(tag)
            self._captured.append((slot, hint))
        return applied

    def observe_seed(self, session, injector, metrics):
        receipt = self.admissions
        if receipt.started or self._captured is not None or session.pt_solver is not self:
            raise RuntimeError("invalid or repeated proposal boundary")
        receipt.started = True
        accepted = []
        self._captured = accepted
        try:
            count = native._seed(session, injector, metrics)
        finally:
            self._captured = None
        if count != len(accepted):
            raise ValueError("native proposal count changed")
        receipt.before = inventory(self)
        if type(self) is _OneLayerStudy:
            self._project_after_admission(accepted)
            receipt.finished = True
            return True
        receipt.finished = True
        return count


class _RebuiltFrames(ProvenanceFrames):
    """The historical ablation retains external entry scopes in the surviving layer."""

    def __init__(self):
        super().__init__()
        self.retained = frozenset()

    def reset(self):
        super().reset()
        self.clean.update(self.retained)


class _RebuiltSelector(ContextSelector):
    projected = False

    def provenance(self, caller, exact, target_closed, args_closed):
        if self.projected:
            return 0
        return super().provenance(caller, exact, target_closed, args_closed)


class _OneLayerStudy(_SplitStudy):
    """Counterfactual only. There is no production mode switch or configurable join."""

    def __init__(self, *args, **kwargs):
        self._projected = False
        super().__init__(*args, **kwargs)
        # Fresh frame state is empty before native load_constraints installs any clones.
        if vars(self._frames) != vars(ProvenanceFrames()):
            raise RuntimeError("native frames already initialized")
        self._frames = _RebuiltFrames()

    def _register_context_scopes(self, opts):
        # Identical to the pinned registration loop except for selector construction.
        self._context_selector = _RebuiltSelector(opts, self._intern)
        self._context_returns = {}
        self._context_progress = False
        self._return_parameters = {}
        self._factory_sites = {}
        self._factory_calls = {}
        for scope in self._scopes.values():
            name, site = self._context_selector.register_scope(scope)
            if name is not None:
                self._return_parameters[scope.scope_id] = name
            if site is not None:
                self._factory_sites[scope.scope_id] = site

    def _join_into(self, slot, val):
        if self._projected and (val.omega_open or val.v_heur):
            val = Value(v_exact=val.all_known_atoms())
        super()._join_into(slot, val)

    def _open(self, site, kind=ids.OpenPortKind.EXT_OPEN_TOP):
        if self._projected:
            return Value.bottom()
        return super()._open(site, kind)

    def _project_after_admission(self, accepted):
        if self._projected or not self.admissions.started or self._captured is not None:
            raise RuntimeError("invalid ablation transition")
        # The old gate may have admitted the peer only. Restore the ordinary
        # anchor first, while all joins still have their native split meaning.
        for slot, hint in accepted:
            if (hint, None) not in self._base_facts.get(slot, ()):
                self.add_base_fact(slot, hint)
        self._frames.retained = self._frames.external
        self._frames.external = frozenset()
        self._context_selector.projected = True
        self._projected = True
        self._publication = None
        self._worklist.clear()
        self._in_queue.clear()
        # This replay is required even on an all-abstain vote.
        self._rederive(tuple(ids.SlotId(i) for i in range(self._intern.slot_count())))
