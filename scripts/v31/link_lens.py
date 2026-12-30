"""Consume only pre-scoring choices, verified again against the locked masked source."""

import json

from scripts.v31.native import ART, canonical
from scripts.v31.tickets import materialize

from pythonstan.untrusted_llm.native_links_v31 import LinkedSeed


def source_seed(uid, limit, static, *, legacy_aliases=True, binding="plain"):
    raw, chooser, index, schedule, _ = materialize(uid)
    rows = json.loads((ART / f"stage2/tickets/{uid}.decisions.json").read_text())
    chosen = {r["key"]: r for r in rows if r["scheduled"]}
    if set(chosen) != set(schedule):
        raise ValueError("Schedule drift")
    exact = {(canonical(u), line) for u, v, line, tag in raw["edges"] if tag == "Exact"}
    decisions = []
    for key in schedule:
        ticket = index[key]
        name = ticket.choices[0] if static else chosen[key]["model"]
        if name in chooser.allowed(ticket):
            decisions.append((ticket.site, name, ticket.site.location in exact))
        elif name is not None:
            raise ValueError("Unindexed target")
    return LinkedSeed(
        chooser.lens, decisions, limit=limit, legacy_aliases=legacy_aliases, binding=binding
    )
