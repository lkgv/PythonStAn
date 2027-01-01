# Before turn two · Output length amendment

**Decision on 2027-01-01.** The research owner asked to expand the completion allowance after inspecting early terminations. This is a prospective change to the [feedback experiment](SCALE3_DIALOGUE.md) after observing part of the [first condition](SCALE3_LIVE_EXTENSION.md). Keep the first condition intact and retain its original all-site denominator. This amendment applies before any second-turn request. It supersedes only the planned feedback token ceiling and the transport timeout. No analysis source, selection rule, ranking threshold, holdout or native proof rule changes.

## Diagnosis

At the first audit of 381 completed property calls, 24 returned the provider reason `length`. All 24 had 6,144 completion tokens, all 6,144 of them classified as reasoning, with no answer characters. The remaining 357 used a median of 539 completion tokens. Those early data are clustered in the first project. Use the final ledger for panel estimates.

The [provider table](https://api-docs.deepseek.com/quick_start/pricing) listed a 384K maximum output on January 1. Use high-effort thinking and a **32,768-token completion limit** on all 627 preselected feedback tasks. Retain a 1,070-item evaluation with 443 unchanged singletons. The same upper limit applies to every project. The limit is shared by reasoning and answer generation. Applying it uniformly avoids mixing different limits within one comparison. A measured difference now includes the extra budget as well as the feedback. Never assume that the single-turn response would have been a prefix of a longer one.

## Isolated transport experiment

Use exactly the first-turn records with the status `truncated`. Every such request receives two additional independent, single-turn tests. Reuse the identical system and user message bytes, method menu, decoding rules and production evidence. No previous answer, observation or new contextual hint is supplied. Neither condition is part of the feedback history. No vote in a primary or feedback run is replaced. No third dialogue turn is added.

| Condition | Thinking | Output budget | Purpose |
|---|---|---:|---|
| Long | High | 32,768 | Estimate recovery by adding headroom |
| Compact | Disabled | 512 | Estimate the cost and coverage of direct JSON |

Seal both finite lists before sending them. Keep each trial once, including abstentions, malformed output and any other failure. Log latency, total and reasoning token counts, nonempty content, provider stop reason, schema-valid answers, nonempty nominations and target matches separately. Record changed matched coverage where observations exist and treat absence of observations as unknown. The subset is selected on failure. This does not estimate performance on easier sites or establish the cause of any individual change on a stochastic backend.

## Cost and isolation

The checked Flash client, official endpoint, JSON mode, zero temperature and no automatic retries remain in use. The client timeout rises to 420 seconds for the new requests. All calls share the durable cost journal, the USD 200 inclusive ceiling and the original reserve for uncertain older spending. Before any request, reserve the full possible peak charge plus a conservative input allowance. Peak output at 32,768 tokens is at most USD 0.0393216 per completion. Compact output at 512 tokens is at most USD 0.0006144. Do not increase the ceiling or relax the internal USD 3 reviews. Store no hidden reasoning, credentials or program snippets in public evidence. Keep the 48 blind projects untouched.
