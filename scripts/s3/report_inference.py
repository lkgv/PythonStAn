"""Regenerate the S3 inference report solely from the published receipts."""
from __future__ import annotations

import csv
from decimal import Decimal
from hashlib import sha256
import json
import sys
from types import MappingProxyType

from scripts.v31.cost_audit import group, parse, retired
from scripts.v31.native_report import PUB
from scripts.v31.provider import D, LEDGER, NEW_LIMIT, START_ID
from scripts.v31.s3_commitments import PROJECTS

REPORT = PUB / "SCALE3_INFERENCE.md"
NAMES = MappingProxyType({
    "6": "Supervisor", "39": "Lektor", "40": "Celery", "15": "PyJWT", "17": "DiskCache",
    "23": "Arrow", "28": "WTForms", "41": "Furl", "46": "Mezzanine", "Dev6": "Dev-6",
    "Scale3": "Scale-3", "All": "Combined",
})
FIELDS = ("roles", "seeds", "PropertyInvocation", "ClassEnvelope", "AttrTypeEnvelope",
          "InterMethodDictMap", "OnNormalReturn", "AttrPrefixDispatch", "lookup", "All")


def read(name):
    with (PUB / (name+".csv")).open() as f:
        return list(csv.DictReader(f))


def table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|---|" + "---:|" * (len(headers)-1)]
    for row in rows:
        assert len(row) == len(headers)
        out.append("| " + " | ".join(str(v) for v in row) + " |")
    return "\n".join(out)


def count(row, name):
    return format(int(row[name]), ",")


def number(row, name, digits=2):
    return format(Decimal(row[name]), f",.{digits}f")


def operation(name, row):
    return (name, count(row, "requests"), count(row, "ok"), count(row, "input_tokens"),
            count(row, "cache_hit_tokens"), number(row, "cache_pct")+"%", count(row, "completion_tokens"),
            number(row, "p50_ms", 0), number(row, "p95_ms", 0), number(row, "p99_ms", 0),
            number(row, "estimated_usd", 6), number(row, "peak_usd", 6))


def volumes(index):
    a = ("Project", "Calls", "OK", "Input", "Cached", "KV", "Output",
         "p50 ms", "p95 ms", "p99 ms", "Est. USD", "Peak USD")
    keys = [*(str(uid) for uid in PROJECTS), "Scale3", "Dev6", "All"]
    one = table(a, (operation(NAMES[k], index[k, "All"]) for k in keys))
    two = table(("Task", *a[1:]), (operation(k, index["All", k]) for k in FIELDS if ("All", k) in index))
    return one, two


def cohorts():
    total = parse()
    excluded = retired(total)
    new = total[START_ID:]
    pilot = [r for r in new if r["request_sha256"] in excluded]
    active = [r for r in new if r["request_sha256"] not in excluded]
    upper = sum(Decimal(r["peak_usd"]) for r in new)
    labels = ("Before increase", "Retired pilot", "S2R", "Increment including pilot", "All known attempts")
    values = (total[:START_ID], pilot, active, new, total)
    rows = [group(name, sample) for name, sample in zip(labels, values, strict=True)]
    balance = Decimal(NEW_LIMIT)/D - upper
    names = ("experiment", "requests", "input_tokens", "cache_hit_tokens", "completion_tokens",
             "estimated_usd", "peak_usd")
    out = table(("Account", "Calls", "Input", "Cached", "Output", "Est. USD", "Peak USD"),
                ([format(r[k], ",") if isinstance(r[k], int) else r[k] for k in names] for r in rows))
    return out, balance


def decision_tables(index):
    groups = [*(str(uid) for uid in PROJECTS[:3]), "Scale3", "Dev6", "All"]
    by = {(r["scope"], r["task"], r["outcome"]): int(r["n"]) for r in read("scale3_decision_histogram")}
    seed, roles = [], []
    for g in groups:
        if (g, "seeds") not in index:
            continue
        s = index[g, "seeds"]
        reasons = json.loads(s["reasons"])
        sizes = [by[g, "seeds", str(i)] for i in range(4)]
        missing = sizes[0] - reasons.get("active abstention", 0)
        assert sum(sizes[1:]) == int(s["with_targets"])
        seed.append((NAMES[g], s["items"], s["with_targets"], *sizes[1:], s["targets"],
                     reasons.get("active abstention", 0), missing, s["normalized"], s["follow"]))
        r = index[g, "roles"]
        classes = ("KEEP", "BUILDER_INIT", "DISPATCH_ROUTER", "COLD_SINK",
                   "WRAPPER_DECORATOR", "PROVENANCE_HUB", "no_vote")
        counts = tuple(by.get((g, "roles", v), 0) for v in classes)
        assert sum(counts) == int(r["seats"])
        roles.append((NAMES[g], r["items"], count(r, "seats"), *counts))
    a = table(("Panel", "Offers", "Nonempty", "1", "2", "3", "Symbols", "Abstain", "Other empty",
               "Normalized", "Lookup"), seed)
    b = table(("Panel", "Batches", "Scopes", "Keep", "Builder", "Router", "Sink", "Wrapper", "Hub", "Missing"), roles)
    return a, b


def proposals(votes, costs):
    data = []
    for task in FIELDS:
        if task in ("roles", "seeds", "lookup", "All"):
            continue
        x, y = votes["All", task], costs["All", task]
        residual = int(x["items"]) - int(x["proposed"]) - int(x["abstain"])
        data.append((task, count(x, "items"), count(x, "proposed"), x["abstain"], residual,
                     count(y, "minimum"), number(y, "median", 1), count(y, "maximum"),
                     y["below2500"], y["band"], y["above4500"]))
    return table(("Contract", "Tasks", "Requests", "Abstain", "Other", "Min", "Median", "Max",
                  "< 2,500", "2,500–4,500", "> 4,500"), data)


def reconcile(cache, votes, top):
    assert cache["integrity"] == "ok" and cache["unchanged_database"]
    assert cache["ledger_sha256"] == sha256(LEDGER.read_bytes()).hexdigest()
    assert cache["cache_hits"] == cache["identical_batch_replies"] + cache["smoke_replies"] + cache["quarantined_replies"]
    assert cache["cache_hits"] == START_ID + cache["quarantined_replies"] + int(top["requests"])
    totals = {task: row for (scope, task), row in votes.items() if scope == "All"}
    assert set(totals) == set(FIELDS) - {"All", "lookup"}
    assert sum(int(r["items"]) for r in totals.values()) == 5967
    assert 5967 + int(totals["seeds"]["follow"]) == int(top["requests"])


def build():
    prices = {(r["experiment"], r["task"]): r for r in read("scale3_inference_price")}
    costs = {(r["experiment"], r["family"]): r for r in read("body_scale_cost")}
    votes = {(r["project"], r["task"]): r for r in read("body_scale_decisions")}
    top = prices["All", "All"]
    account, free = cohorts()
    projects, tasks = volumes(prices)
    seed, roles = decision_tables(votes)
    cache = json.loads((PUB / "cache_audit.json").read_bytes())
    status = costs["All", "All"]
    assert all(status[k] == top[k] for k in ("requests", "estimated_usd", "peak_usd", "input_tokens"))
    assert len(read("scale3_inference_windows")) == 47
    reconcile(cache, votes, top)
    return f"""# Pyxis 3.1 · S3 inference and decision audit

[S2R lock](SCALE3_S2R_PREFLIGHT.md) · [Full-build alignment](SCALE3_ALIGNMENT.md) · [Census](SCALE3_CENSUS.md) · [Trial design](SCALE3_REGISTRATION.md)

**DeepSeek Flash returned {count(top, "ok")} successful responses out of {count(top, "requests")} operations.** The active pool covers 5,967 initial requests in 47 sealed batches and {votes["All", "seeds"]["follow"]} follow-ups. The provider recorded {count(top, "input_tokens")} input tokens, {count(top, "completion_tokens")} output tokens and **{number(top, "cache_pct")}%** prefix-cache hits by input token. The preregistered cache target was 60%. There were {status["truncated"]} truncated responses and {status["invalid_json"]} invalid JSON responses.

This milestone counts proposals. The native verifier decides whether each proposal can affect a call, a fact or a schedule. The [frozen micro gate](DYNMICRO_ACCEPTANCE.md) remains passed. The 48 held-out projects remain blind. The earlier pilot was already visible when the directive arrived. The [retirement record](scale3_retired.json) accounts for that exposure and spending.

## Costs and latency

{projects}

The first nine rows are disjoint. The final three are summaries. Dev-6 uses its locked historical role, seed and non-property decisions. Its 166 new requests cover composite property hypotheses only. The three large development projects have new S2R inputs in all task families.

{tasks}

The provider calls ran with up to five concurrent requests, one job file at a time. The first request on each project was a singleton. The initial request order was Supervisor, Dev-6, Lektor and Celery. The journal records {number(top, "aggregate_latency_s")} seconds of aggregate request latency. The interval between the first recorded start and the latest start plus its latency is approximately {number(top, "span_estimated_s")} seconds. It includes gaps between launches. Percentiles use the nearest rank over request latency, excluding time before a request started.

## Spending authorization

{account}

The new USD 50 ceiling starts after attempt 2,653. Earlier reserve-only entries do not count as calls. The retired pilot covers IDs 2,654–3,699. The replacement study begins at 3,700. After charging the new requests and pilot at peak rates, the remaining allowance is **USD {free:.9f}**. Ledger estimates use the applicable time band and the provider's token counts. Provider invoices are unavailable.

Within S2R, cached input costs USD {top["hit_usd"]}, uncached input USD {top["miss_usd"]} and output USD {top["output_usd"]}. Pricing all input as uncached at each request's original time band, with output held fixed, would cost USD {top["no_cache_usd"]}. The difference is USD {top["discount_usd"]} ({number(top, "saving_pct")}%). The calculation reuses the recorded token counts. Each distinct request has a journal entry. A provider cache hit can include text from earlier development work.

## What the decoder retained

{seed}

Nonempty means at least one source-compatible target. The next three columns count response sets of each size. Other empty includes rejected sets, unknown symbols and any remaining reasons in the [decision ledger](body_scale_decisions.csv). Normalization requires a unique exact signature in a displayed menu. Its count is independent of admission.

{roles}

Keep retains the static role. An explicit role may also agree with that role. The table measures coverage of proposed ballots, so it does not count schedule changes or observed gains.

{proposals(votes, costs)}

Requests in this table are proposals that ask the trusted checker to verify a contract. Prompt-size bands use actual billed input tokens for each operation. The request plan and the cost audit keep model output length separate from model input length. Repeated property verification visits and deterministic enumeration are charged to solver CPU.

{reproduction(cache)}"""


def reproduction(cache):
    return f"""## Reconciliation and replay

The private audit verified SQLite integrity and all {cache["cache_hits"]:,} responses. Of these, {cache["identical_batch_replies"]:,} matched active or historical batch files, {cache["quarantined_replies"]:,} came from the retired pilot, and {cache["smoke_replies"]} came from a separate smoke test. The database digest was identical before and after this audit. The public files include request and answer digests, aggregate decisions, token counts and prices. Raw prompts and response envelopes stay private.

- [Batch windows](scale3_inference_windows.csv) and [price decomposition](scale3_inference_price.csv)
- [Per-family cost](body_scale_cost.csv), [decision histogram](scale3_decision_histogram.csv) and [signed operations](scale3_decision_log.json)
- [Journal](../../api_cost_ledger.csv), [accounting](api_accounting.csv) and [private audit receipt](cache_audit.json)

Run the following commands with Python 3.12 and assertions enabled. They require no credentials or network connection.

```sh
python -m scripts.v31.s3_freeze
python -m scripts.v31.s3_commitments
python -m scripts.v31.cost_audit
python -m scripts.v31.s3_api
python -m scripts.s3.inference
python -m scripts.s3.report_inference
```
"""


if __name__ == "__main__":
    if not __debug__ or sys.argv[1:] not in ([], ["--build"]):
        raise ValueError("Use --build or no arguments for exact public replay")
    text = build()
    if sys.argv[1:]:
        REPORT.write_text(text)
    assert REPORT.read_text() == text
    print(REPORT.name, len(text))
