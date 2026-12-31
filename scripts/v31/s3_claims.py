"""Source-only, position-bound nonlocal contracts with separate caller and writer slices."""
from __future__ import annotations

import ast
from dataclasses import asdict
from collections import Counter

from pythonstan.tcb_core.options import ContractKind as K
from pythonstan.untrusted_llm.fixpoint_prompts import clip, compact, take
from scripts.v31.fp_obligations import ScopeBook, Task
from scripts.v31.fp_questions import job, region, skeleton
from scripts.v31.s3_directory import composite

INSTRUCTION = (
    "ClaimIR PropertyInvocation. Trace the base receiver and the field or descriptor read into "
    "the final method. Consider ordinary fields, inherited initialization, @property and "
    "@cached_property, all writes, overrides and positional and keyword arity. Identify the "
    "single project declaration that implements the final method (never the getter). "
    "A candidate name is not evidence. Reject a conditional store, escaped or unknown "
    "value, open mutation, custom lookup, or unresolved alternatives. Return only "
    '{"members":["fully.qualified.method"]} or {"members":[]} if uncertain.'
)


def family(lens, owner):
    return (owner, *sorted(lens.ancestry(owner) & lens.classes.keys()))


def getters(lens, owner, label):
    return tuple(q for name in family(lens, owner)
                 if (q := name + "." + label) in lens.defs and lens.defs[q].node.decorator_list)


def _attributes(lens, site):
    name = site.node.func.value.attr
    reads = getters(lens, site.host.owner, name)
    attrs = {name}
    for getter in reads:
        for a in ast.walk(lens.defs[getter].node):
            if isinstance(a, ast.Attribute) and isinstance(a.value, ast.Name):
                attrs.add(a.attr)
    return attrs, reads


def _writers(lens, site, attrs):
    owners = family(lens, site.host.owner)
    return sorted({f for a in attrs for f, *_ in lens.writers.get(a, ())
                      if f in lens.defs and lens.defs[f].owner in owners})


def access(lens, site):
    attrs, reads = _attributes(lens, site)
    writers = _writers(lens, site, attrs)
    targets = [q for q in lens.by_short.get(site.requested, ()) if lens.defs[q].owner]
    others = dict.fromkeys([*reads, *writers, *targets])
    related = tuple(q for q in others if q != site.host.name and q not in lens.ambiguous)
    if not related or not targets or not (reads or writers):
        return None
    args = site.node
    span = ".".join(str(v) for v in (args.lineno, args.col_offset, args.end_lineno, args.end_col_offset))
    priority = 2 * bool(reads) + bool(writers)
    task = Task(K.PROPERTY.value, site.host.name, span, related[:20], clip(ast.unparse(args), 300), priority)
    return task, sorted(attrs), reads, writers, targets


def candidates(d):
    # Admit the first unmodified bound formal only, as required by the native bridge.
    for site in d.prod.calls.values():
        if not composite(site) or not site.host.owner or site.host.name in d.prod.ambiguous:
            continue
        node = site.host.node
        args = (*node.args.posonlyargs, *node.args.args)
        if not args or node.decorator_list or args[0].arg != site.node.func.value.value.id:
            continue
        proof = access(d.prod, site)
        if proof is not None:
            yield proof


def composite_job(d, proof):
    t, attrs, reads, writers, targets = proof
    lens = d.prod
    fn = lens.defs[t.scope]
    signatures = [lens.defs[q].signature for q in sorted(targets)]
    support = [[q, region(lens.defs[q], attrs[0], 700)] for q in dict.fromkeys([*reads, *writers]) if q != t.scope]
    payload = dict(task=INSTRUCTION, family=t.kind, scope=t.scope, span=t.subject,
                   focus=t.focus, caller=region(fn, t.focus.split("(")[0], 920),
                   skeleton=take([skeleton(lens, q) for q in family(lens, fn.owner)], 1170),
                   paths=attrs[:10], definitions=take(support, 2190), methods=take(signatures, 940))
    if not payload["definitions"] or not payload["methods"]:
        return None
    return d.book.job("contracts", payload, tokens=176)


def questions(d, include_other=True):
    if include_other:
        for t in ScopeBook(d.prod).tasks():
            yield t, job(d, t)
    keys = set()
    proofs = sorted(candidates(d), key=lambda x: (-x[0].priority, x[0].key))
    for candidate in proofs:
        t = candidate[0]
        if req := composite_job(d, candidate):
            assert t.key not in keys
            keys.add(t.key)
            yield t, req


def stream(d, large):
    if large:
        # Ask about each eligible production definition, using disjoint repo batches.
        for i, (scopes, req) in enumerate(d.batches(limit=len(d.policy))):
            yield dict(role_batch=i, scopes=scopes), req
    for t, req in questions(d, large):
        assert t.scope in d.prod.defs and t.related
        assert all(q != t.scope and (q in d.prod.defs or q in d.prod.classes) for q in t.related)
        yield dict(task=asdict(t), key=t.key), req
    if large:
        for key, ticket in d.open.items():
            yield dict(site=key), d.seed_job(ticket)


def counts(rows):
    return Counter(r["task"]["kind"] if "task" in r else
                   "roles" if "scopes" in r else "seeds" for r in rows)
