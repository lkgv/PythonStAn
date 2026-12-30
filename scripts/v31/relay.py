"""Rebuild the original pilot with the same 92 pinned requests. Isolated from v3.1 tuning."""

import json
import sys

from scripts.v31.provider import PRIVATE, ROOT, connect


def task(ident, r):
    return dict(
        label="relay." + ident,
        messages=r["messages"],
        thinking=r["thinking"]["type"] == "enabled",
        max_tokens=r["max_tokens"],
    )


def main():
    from harness.run_deepseek_batch import canonical, load_batch, response

    p = ROOT / "_llm_tuning_workspace/artifacts/relay/live_baseline_requests.jsonl"
    jobs, digest = load_batch(p)
    if (
        digest != "21d7b623dafe569643df7f1df7f45f802dd90917092769e685f4380a2fde500f"
        or len(jobs) != 92
    ):
        raise ValueError("Unexpected baseline")
    if sys.argv[1] == "prepare":
        (PRIVATE / "relay.json").write_text(canonical([task(k, v) for k, v in jobs.items()]))
    elif sys.argv[1] == "ingest":
        db = connect()
        rows = []
        for k, v in jobs.items():
            item = db.execute(
                "select * from attempts where label=? and envelope is not null", ("relay." + k,)
            ).fetchone()
            assert item["prompt"] == canonical(task(k, v))
            r = json.loads(item["envelope"])
            raw = {
                **r,
                "choices": [
                    {"message": {"content": r["content"]}, "finish_reason": r["finish_reason"]}
                ],
            }
            row = response(
                raw,
                k,
                digest,
                [{"started": item["started"], "attempt": 1, "elapsed_ms": r["latency_ms"]}],
            )
            rows.append(canonical(row))
        (PRIVATE / "relay_receipts.jsonl").write_text("\n".join(rows) + "\n")
        print("Attested", len(rows))
    else:
        raise ValueError("Unknown option")


if __name__ == "__main__":
    main()
