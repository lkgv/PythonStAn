"""Replay every paired prompt and successful target on pinned, stripped source alone."""

import json
from hashlib import sha256

from scripts.v31.native import DEV, mask
from scripts.v31.native_report import PUB
from scripts.v31.order_control import LOCK, RESULT, intent, receipt, request
from scripts.v31.provider import canonical
from scripts.v31.score_open import VARIANTS

from pythonstan.frontend.semantic_index_v31 import Lens, token_id
from pythonstan.untrusted_llm.investigate_v31 import Investigator, Ticket


def check_job(uid, chooser, t, option, meta, decision):
    job = request(uid, t.ident, chooser, t, option)
    job["label"] = meta["label"]
    assert receipt(job) == meta["request"]
    assert intent(job) == meta["wire"]
    tools = option.endswith(".1")
    if decision["target"] is not None:
        text = canonical(dict(target=token_id(decision["target"])))
        result, reason = chooser.choose(t, text, tools)
        assert decision == dict(target=result, reason=reason)


def verify(uid, design, answers, root):
    source = json.loads((PUB / "method_choices.json").read_text())[str(uid)]["source"]
    lens = Lens(root, legacy_locations=True)
    assert lens.digest == source
    index = {sha256(c.site.encode()).hexdigest()[:14]: c for c in lens.calls.values()}
    assert len(index) == len(lens.calls)
    chooser = Investigator(lens, ())
    count = 0
    for r in design:
        if r["uid"] != uid:
            continue
        key = r["key"]
        t = Ticket(index[key], tuple(r["ordered"]), tuple(r["extras"]), ())
        for opt, arm in VARIANTS.items():
            check_job(uid, chooser, t, opt, r["conditions"][arm], answers[uid, key][arm])
            count += 1
    print(uid, count, "source-verified conditions", flush=True)
    return count


def replay():
    plan = json.loads(LOCK.read_text())["tickets"]
    answers = {(r["uid"], r["key"]): r["decisions"] for r in json.loads(RESULT.read_text())}
    assert sum(verify(uid, plan, answers, mask(uid)) for uid in DEV) == len(answers) * 4 == 944


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions")
    replay()
