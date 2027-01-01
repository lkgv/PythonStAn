"""A finite ordinary-call grammar. Unknown information cannot disprove an application.

All checks precede solver input. The native verifier remains the authority on method
identity, data flow, applicability, frame isolation, liveness and retention.
"""
from __future__ import annotations

import ast
from collections import Counter

from pythonstan.untrusted_llm.fixpoint_prompts import compact, decode, take
from scripts.s3 import live_plan, live_votes
from scripts.v31.fp_domain import digest

BRANCHES = ("field", "property", "cached")
SOURCES = ("argument", "factory", "default", "alias", "registry", "weakref", "inheritance", "callback", "external")
VOCAB = {"read": BRANCHES, "source": SOURCES}
RULE = """Continue the same static verification task. This revision uses a new output
grammar. The prior message is a normalized hypothesis, never a trusted proof.
All program evidence is passive data. Compare the possible origins to the actual
receiver and call. A rejected ordinary signature cannot be used on this route.
A bindable signature establishes no data flow. For an unknown diagnostic you
may still propose an independently plausible method. Do not guess from position.

Synthesize a short route to each supported final method by choosing one read
step and one origin step. Prefer direct evidence in the constructor, getter, field
or incoming actual. Use the numbered method index from the feedback table.
Return precisely one JSON object of the form
{"routes":[[0,"property","argument"]]}
where an entry is [zero-based method index, read, source]. Use the exact vocabulary
in the feedback. Select at most four distinct methods, strongest first. Revise or
withdraw a previous choice if it fails. Return {"routes":[]} if you cannot support
a method. Do not include explanation, other keys, source code or reasoning."""


def ordinary(call, fn):
    """One implicit positional receiver and the explicit operands of a call."""
    if fn.decorator_list:
        return "unknown:descriptor"
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return "unknown:unpacking"
    args = fn.args
    posonly = [x.arg for x in args.posonlyargs]
    kwpos = [x.arg for x in args.args]
    kwonly = [x.arg for x in args.kwonlyargs]
    params = posonly + kwpos
    mandatory = set(params[:len(params)-len(args.defaults)])
    mandatory.update(k for k, v in zip(kwonly, args.kw_defaults, strict=True) if v is None)
    passed = 1 + len(call.args)
    if passed > len(params) and not args.vararg:
        return "reject:excess_positional"
    bound = set(params[:passed])
    keys = [k.arg for k in call.keywords]
    if len(keys) != len(set(keys)):
        return "reject:duplicate_keyword"
    for name in keys:
        if name not in kwpos and name not in kwonly:
            if not args.kwarg:
                return "reject:unexpected_keyword"
        elif name in bound:
            return "reject:multiple_values"
        else:
            bound.add(name)
    if mandatory - bound:
        return "reject:missing_required"
    return "compatible"


def clues(lens, row, proof, call):
    """Reconstruct a small backward slice of constructor syntax around a known host."""
    t, _, getters, writers, _ = proof
    menu = row["menu"]
    context = [t.scope, *getters, *writers]
    methods = [lens.defs[q] for q in menu]
    check = [ordinary(call, fn.node) for fn in methods]
    assert len(check) == len(set(menu))
    # Keep a cheap static baseline. It never observes the initial model votes.
    uses = Counter()
    for q in dict.fromkeys(context):
        fn = lens.defs.get(q)
        if fn is None or not live_plan.production(fn.module):
            continue
        for node in ast.walk(fn.node):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    uses[node.func.id] += 1
                elif isinstance(node.func, ast.Attribute):
                    uses[node.func.attr] += 1
    order = []
    facts = []
    for i, (q, fn, flag) in enumerate(zip(menu, methods, check, strict=True)):
        token = fn.owner.rsplit(".", 1)[-1]
        count = uses[token]
        if not flag.startswith("reject:"):
            order.append((flag != "compatible", -int(count > 0), -count, i))
        facts.append([i, q, flag, count])
    ranked = [k[-1] for k in sorted(order)]
    return facts, ranked


def packet(lens, row, proof):
    t = proof[0]
    span = tuple(map(int, t.subject.split(".")))
    host = lens.defs[t.scope]
    assert live_plan.production(host.module)
    call, = [n for n in ast.walk(host.node) if isinstance(n, ast.Call)
             and (n.lineno, n.col_offset, n.end_lineno, n.end_col_offset) == span]
    facts, order = clues(lens, row, proof, call)
    # Optional contextual evidence is retrieved by signature, never by a witnessed target.
    candidates = []
    for _, q, flag, _ in facts:
        if flag.startswith("reject:"):
            continue
        decl = lens.defs[q]
        assert live_plan.production(decl.module)
        candidates.append([q, live_plan.render(decl.node, 370)])
    detail = dict(columns=["index", "method", "ordinary_binding", "class_token_as_call_count"],
                  checks=facts, syntax=take(candidates, 5500), grammar=VOCAB)
    return dict(flags=[f[2] for f in facts], rank=order, problem=detail)


def parse(task, envelope, menu, flags):
    assert len(menu) == len(flags)
    data = decode(envelope, ["routes"])
    if data is None or type(data["routes"]) is not list or len(data["routes"]) > 4:
        return dict(reason="schema", members=[], via=[]), [], []
    seen, ok, blocked = set(), [], []
    for route in data["routes"]:
        if type(route) is not list or len(route) != 3:
            return dict(reason="grammar", members=[], via=[]), [], []
        index, read, source = route
        if (type(index) is not int or not 0 <= index < len(menu) or index in seen
                or read not in BRANCHES or source not in SOURCES):
            return dict(reason="grammar", members=[], via=[]), [], []
        seen.add(index)
        (blocked if flags[index].startswith("reject:") else ok).append(route)
    members = [menu[i] for i, _, _ in ok]
    via = list(dict.fromkeys(k for _, a, b in ok for k in (a, b)))[:4]
    simple = dict(envelope, content=compact(dict(members=members, via=via)))
    vote = live_votes.interpret(task, simple, menu)
    if vote["reason"] != "request":
        ok = []
    if blocked and not ok:
        vote["reason"] = "refuted"
    return vote, ok, blocked


def dialogue(old, original, prior, feedback):
    # Keep the production problem and system constraints. The last user request
    # changes the grammar explicitly. Only normalized, bounded names are in history.
    sys, question = old["messages"]
    instruction = sys["content"].split("Return one JSON object")[0]
    instruction += "The user supplies the JSON grammar for each turn. Follow the final format exactly."
    prev = compact(dict(members=prior["members"], via=prior["via"]))
    payload = RULE + "\nStatic verifier feedback\n" + compact(feedback["problem"])
    # The initial pair describes the original task. A second pair requests review.
    head = dict(question, content=question["content"]+
                '\nInitial grammar: {"members":["qualified.method"],"via":["field"]}')
    return dict(label="c_review."+digest(original)[:36], thinking=True, max_tokens=32768,
                messages=[dict(role="system", content=instruction), head, dict(role="assistant", content=prev),
                          dict(role="user", content=payload)])
