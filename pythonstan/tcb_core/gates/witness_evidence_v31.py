"""Support for additive call queries in a single solver publication.

A receiver carries either an existing allocation identity or an open nominal
hypothesis. No hypothesis constructs an atom. Transfer steps extend the proof
of a reachable operand. Uncertain transfers discard exact authority.
"""
from __future__ import annotations
from collections import defaultdict
from dataclasses import dataclass

from pythonstan.tcb_core.global_base.contract_records_v31 import (
    Origin as Origin, Receiver as Receiver, Step as Step,
)
from pythonstan.tcb_core.lattice.intern_table import SlotKind, AtomKind


@dataclass(frozen=True,slots=True)
class Evidence:
    anchors: dict
    allocations: dict
    known: frozenset
    blocked: frozenset
    closed: frozenset
    visited: frozenset
    exact: frozenset
    polluted: frozenset


def _place(kind,owner,label):
    if kind in (SlotKind.VAR,SlotKind.PARAM):
        return ("v",owner,label)
    if kind is SlotKind.FIELD_CONST:
        return ("f",owner,label)
    if kind is SlotKind.RET:
        return ("r",owner,"")
    return None


def _instances(positive, atoms, prior):
    """A concrete instance needs a physical site and its own class edge."""
    for token in positive:
        category, typ, site = atoms(token)
        if category is not AtomKind.INSTANCE or not typ or site is None or site < 0:
            continue
        if (site, typ) in prior:
            yield token, typ, site


def roots(units, frames, slots, atoms, prior, closed, polluted):
    """Collect positive inputs without interning new values or mutating the solver."""
    seed=defaultdict(list)
    allocations={}
    known=set()
    blocked=set()
    for i,key,positive,mixed,opaque in slots:
        kind,owner,label,ver=key
        if ver: continue
        place=_place(kind,owner,label)
        if place is None: continue
        body=kind is not SlotKind.FIELD_CONST
        if body and owner in frames:
            blocked.add(place)
            continue
        if positive and not mixed and not opaque:known.add(place)
        if mixed or not positive:
            continue
        for token,typ,site in _instances(positive, atoms, prior):
            seed[place].append((i,token,typ,site))
            allocations[site,typ]=token
    return Evidence(dict(seed),allocations,frozenset(known),frozenset(blocked),
                    frozenset(closed),frozenset(frames),frozenset(prior),frozenset(polluted))


def read(s,units,polluted):
    def slots():
        for i,v in sorted(s._vals.items()):
            key=s._intern.get_slot(i)
            yield i,(key.kind,key.owner_id,key.key_label,key.version_tag),tuple(v.v_exact),bool(v.v_heur),bool(v.omega_open)
    def atoms(i):
        a=s._intern.get_atom(i)
        return a.kind,a.class_qualname,a.alloc_stmt_id
    frames=s._frames
    tainted={u for u in units if (u in frames.scopes and u not in frames.clean) or frames.speculative_only(u)}
    prior={(site,e.callee_qualname) for site,e in s.call_edges_by_statement() if e.provenance=="Exact"}
    closed={site for (_,site),e in s._call_evidence.items() if e.callee_closed and not e.binding_errors}
    return roots(units,tainted,slots(),atoms,prior,closed,polluted)
