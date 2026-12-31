"""Format bounded source-only questions and validate answers."""
from __future__ import annotations

import ast
from types import MappingProxyType

from pythonstan.tcb_core.options import ContractKind as K, ContractQuery
from pythonstan.untrusted_llm.fixpoint_prompts import body, clip, compact, decode, take

INSTRUCTIONS = MappingProxyType({
    K.MAP: (
        "Which finite set of literal string keys is established across these different"
        " methods? Return complete keys up to 16. If key space is external but the "
        "values are bounded by project classes, give that complete class set instead."
    ),
    K.FIELD: (
        "Which concrete project classes can this object field hold across the writes "
        "and the read? Give the complete set of qualified project classes."
    ),
    K.PREFIX: (
        "Which qualified repository method declarations can be reached by this "
        "reflective dispatch? Cover the requested prefix under the actual receiver and"
        " inherited alternatives. Include only reachable implementations."
    ),
    K.NORMAL: (
        "Which single project class contains the returned argument on normal return? "
        "For a guard against an identity sentinel instead give the compared formal's "
        "name or the string None for null. Refuse Boolean-only checks."
    ),
    K.ENVELOPE: (
        "Which one to five concrete project classes cover all normal return values "
        "across this factory and its helpers? Include all actual alternatives. Give "
        "qualified names only."
    ),
})
LIMITS = MappingProxyType({K.ENVELOPE: 12, K.NORMAL: 10, K.MAP: 10, K.FIELD: 10, K.PREFIX: 10})
PANEL_LIMITS = MappingProxyType({kind: 48 for kind in LIMITS})
SENTINEL = (
    "Cross-function OnNormalReturn. The producer may return one of its formal "
    "arguments unchanged on a miss. Follow this actual caller, omitted Boolean "
    "defaults, tuple construction or unpack and the identity guard. Which formal "
    "is the fallback? Is its object excluded by the caller on every normal return "
    "of the caller? Return "
    '{"formal":"name","index":1,"sentinel":"symbol","excluded":true} where index '
    "is the tested zero-based tuple position, or -1 if the entire value is tested."
    " Use an empty sentinel and false if no such check. If unknown, return "
    '{"formal":"","index":-1,"sentinel":"","excluded":false}.'
)



def skeleton(lens, symbol):
    cls = lens.classes[symbol]
    lines = []
    for s in cls.body:
        if isinstance(s, ast.Assign):
            lines.append(clip(ast.unparse(s), 175))
        elif isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)):
            lines.append(s.name + "(" + ast.unparse(s.args) + ")")
    return [symbol, list(lens.parents.get(symbol, ())), take(lines, 520)]


def region(fn, needle, limit):
    src = body(fn, 150000)
    if len(src) <= limit:
        return src
    lines = src.splitlines()
    chosen = [lines[0]]
    keep = set()
    for index, line in enumerate(lines[1:], 1):
        if needle in line or any(k in line for k in ("return ", "raise ", " is ", ".register(")):
            keep.update(range(max(1, index - 1), index + 1))
    selected = sorted(keep)
    if sum(len(lines[i]) for i in selected) < limit // 2:
        return clip(src, limit)
    last = 0
    for i in selected:
        if last + 1 != i:
            chosen.append("    ...")
        chosen.append(lines[i])
        last = i
    return clip("\n".join(chosen), limit)


def job(d, t):
    lens = d.prod
    f = lens.defs[t.scope]
    related = []
    sentinel = t.kind == "sentinel"
    for q in t.related:
        if q in lens.classes:
            related.append(skeleton(lens, q))
        else:
            related.append(
                [
                    q,
                    region(
                        lens.defs[q],
                        t.subject if t.kind in (K.MAP.value, K.FIELD.value) else f.short,
                        1350 if sentinel else 800,
                    ),
                ]
            )
    if not related:
        raise ValueError("Requires a second scope")
    evidence = dict(
        scope=t.scope,
        focus=t.focus,
        program=region(f, t.subject, 3100 if sentinel else 1850),
        related=take(related, 1700 if sentinel else 2150),
        enclosing=skeleton(lens, f.owner) if f.owner else [],
    )
    if not evidence["related"]:
        raise ValueError("Context outside envelope")
    if sentinel:
        return d.book.job("sentinel", dict(task=SENTINEL, **evidence), tokens=192)
    kind = K(t.kind)
    instruction = (
        INSTRUCTIONS[kind]
        + ' Use {"members":["symbol1","symbol2"]} or {"members":[]} to abstain. No other keys.'
    )
    evidence.update(task=instruction, family=kind.value, subject=t.subject)
    if kind in (K.MAP, K.FIELD):
        evidence["writes"] = take(
            lens.find_attr_writers(t.subject), max(0, 5750 - len(compact(evidence)))
        )[:8]
    return d.book.job("contracts", evidence, tokens=512)


def answer(t, envelope):
    task = K(t.kind)
    data = decode(envelope, ["members"])
    if data is None or type(data["members"]) is not list:
        return None, "schema"
    if not data["members"]:
        return None, "abstain"
    try:
        q = ContractQuery(t.scope, task, t.subject, tuple(data["members"]))
    except (TypeError, ValueError):
        return None, "schema"
    if (task is K.ENVELOPE and len(q.members) > 5) or (task is K.NORMAL and len(q.members) != 1):
        return None, "cardinality"
    if task is K.PROPERTY and len(q.members) > 4:
        return None, "cardinality"
    return q, "request"
