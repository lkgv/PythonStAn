"""Project native predictions through shared source-only entry and event semantics."""
from __future__ import annotations

from dataclasses import asdict
from pathlib import Path

from pythonstan.clients_and_eval.asyncio_events_v31 import loop_events
from pythonstan.clients_and_eval.entry_events_v31 import _split
from pythonstan.tcb_core.gates.finite_extended_v31 import prove_extended
from pythonstan.tcb_core.gates.finite_properties_v31 import prove_descriptors
from pythonstan.tcb_core.gates.finite_v31 import prove
from pythonstan.untrusted_llm.entry_prompt_v31 import closure, structure
from scripts.v31.finite_trials import project
from scripts.v31.fp_domain import digest
from scripts.v31.fp_micro import source_only
from scripts.v31.fp_micro_surface import MicroDirectory
from scripts.v31.native import pairs

VIEWS = ("native", "entry", "events", "historical_entry", "historical_events")


def sources(root: Path):
    text = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).with_suffix("")
        name = ".".join(rel.parts).removesuffix(".__init__")
        assert name not in text
        text[name] = path.read_text(encoding="utf8")
    return text


def reference_proposals(engine):
    for item in engine.opportunities():
        selected, _ = engine.validate(item, structure(engine, item))
        for target in selected:
            yield item.site.host.name, target


class EntryQuery:
    """No trace, answer or case classification is provided to these clients."""

    def __init__(self, root, base):
        source_only(root)
        self.source = base["source_sha256"]
        self.text = sources(root)
        module, symbol = base["entry"]
        self.entry = module + "." + symbol
        self.basic, _ = prove(root, module, symbol)
        self.extended, self.reason = prove_extended(root, module, symbol)
        self.descriptor = None
        if self.extended is None:
            self.descriptor, _ = prove_descriptors(root, module, symbol)
        self.proof = self.extended or (self.descriptor.invocation if self.descriptor else None)
        self.extra = set()
        if not self.basic:
            self.extra.update(reference_proposals(MicroDirectory(root, base).engine))

    def record(self):
        return dict(
            entry=self.entry, basic=bool(self.basic), extended=bool(self.extended),
            descriptor=bool(self.descriptor), structural=sorted(self.extra),
            certificate=digest(asdict(self.proof)) if self.proof else None,
            basic_digest=digest(asdict(self.basic)) if self.basic else None,
            allocations=len(self.proof.allocations) if self.proof else 0,
        )

    def apply(self, row):
        assert row["source_sha256"] == self.source and ".".join(row["entry"]) == self.entry
        native = pairs(row["edges"])
        core = project(native, self.basic)
        projected = _split(core, self.proof).calls
        events = loop_events(self.text, projected)
        # Historical structural hypotheses are fenced off from the primary analysis.
        connected = _split(closure(core, self.entry, self.extra), self.proof).calls
        prior = loop_events(self.text, connected)
        views = dict(native=native, entry=projected, events=events.pairs,
                     historical_entry=connected, historical_events=prior.pairs)
        assert tuple(views) == VIEWS
        return views, dict(
            removed_on_entry=sorted(native - projected), added_on_entry=sorted(projected - native),
            ancestor=sorted(events.added), provenance=[asdict(e) for e in events.events],
        )
