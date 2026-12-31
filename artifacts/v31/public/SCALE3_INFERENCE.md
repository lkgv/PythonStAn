# Pyxis 3.1 · S3 inference and decision audit

[S2R lock](SCALE3_S2R_PREFLIGHT.md) · [Full-build alignment](SCALE3_ALIGNMENT.md) · [Census](SCALE3_CENSUS.md) · [Trial design](SCALE3_REGISTRATION.md)

**DeepSeek Flash returned 5,967 successful responses out of 5,967 operations.** The active pool covers 5,967 initial requests in 47 sealed batches and 0 follow-ups. The provider recorded 18,422,958 input tokens, 110,472 output tokens and **78.68%** prefix-cache hits by input token. The preregistered cache target was 60%. There were 0 truncated responses and 0 invalid JSON responses.

This milestone counts proposals. The native verifier decides whether each proposal can affect a call, a fact or a schedule. The [frozen micro gate](DYNMICRO_ACCEPTANCE.md) remains passed. The 48 held-out projects remain blind. The earlier pilot was already visible when the directive arrived. The [retirement record](scale3_retired.json) accounts for that exposure and spending.

## Costs and latency

| Project | Calls | OK | Input | Cached | KV | Output | p50 ms | p95 ms | p99 ms | Est. USD | Peak USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 1,788 | 1,788 | 5,289,115 | 4,526,658 | 85.58% | 32,917 | 819 | 1,247 | 1,660 | 0.147699 | 0.295397 |
| Lektor | 1,100 | 1,100 | 3,357,228 | 2,585,984 | 77.03% | 20,102 | 807 | 1,231 | 1,595 | 0.135506 | 0.271012 |
| Celery | 2,913 | 2,913 | 9,238,045 | 6,971,520 | 75.47% | 55,241 | 827 | 1,297 | 1,804 | 0.394038 | 0.788076 |
| PyJWT | 4 | 4 | 12,638 | 9,728 | 76.97% | 77 | 756 | 972 | 972 | 0.000512 | 0.001024 |
| DiskCache | 78 | 78 | 253,415 | 194,816 | 76.88% | 1,117 | 847 | 1,254 | 1,481 | 0.010044 | 0.020089 |
| Arrow | 30 | 30 | 93,065 | 71,808 | 77.16% | 279 | 814 | 1,305 | 1,315 | 0.003571 | 0.007143 |
| WTForms | 9 | 9 | 27,777 | 20,736 | 74.65% | 175 | 788 | 1,078 | 1,078 | 0.001223 | 0.002447 |
| Furl | 43 | 43 | 145,315 | 109,312 | 75.22% | 541 | 792 | 1,046 | 1,185 | 0.006053 | 0.012106 |
| Mezzanine | 2 | 2 | 6,360 | 4,608 | 72.45% | 23 | 739 | 1,292 | 1,292 | 0.000290 | 0.000581 |
| Scale-3 | 5,801 | 5,801 | 17,884,388 | 14,084,162 | 78.75% | 108,260 | 821 | 1,273 | 1,690 | 0.677242 | 1.354485 |
| Dev-6 | 166 | 166 | 538,570 | 411,008 | 76.31% | 2,212 | 827 | 1,208 | 1,451 | 0.021695 | 0.043389 |
| Combined | 5,967 | 5,967 | 18,422,958 | 14,495,170 | 78.68% | 110,472 | 821 | 1,272 | 1,688 | 0.698937 | 1.397874 |

The first nine rows are disjoint. The final three are summaries. Dev-6 uses its locked historical role, seed and non-property decisions. Its 166 new requests cover composite property hypotheses only. The three large development projects have new S2R inputs in all task families.

| Task | Calls | OK | Input | Cached | KV | Output | p50 ms | p95 ms | p99 ms | Est. USD | Peak USD |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| roles | 578 | 578 | 1,852,412 | 1,420,792 | 76.70% | 30,756 | 874 | 1,282 | 1,575 | 0.087459 | 0.174918 |
| seeds | 3,937 | 3,937 | 11,987,376 | 9,437,002 | 78.72% | 59,111 | 811 | 1,299 | 1,761 | 0.446334 | 0.892667 |
| PropertyInvocation | 1,070 | 1,070 | 3,404,659 | 2,717,440 | 79.82% | 16,482 | 814 | 1,164 | 1,436 | 0.121124 | 0.242249 |
| ClassEnvelope | 123 | 123 | 382,731 | 298,624 | 78.02% | 1,838 | 873 | 1,235 | 1,552 | 0.014615 | 0.029229 |
| AttrTypeEnvelope | 144 | 144 | 432,311 | 338,176 | 78.23% | 1,223 | 824 | 1,154 | 1,639 | 0.015869 | 0.031737 |
| InterMethodDictMap | 89 | 89 | 280,376 | 218,496 | 77.93% | 817 | 829 | 1,330 | 2,890 | 0.010428 | 0.020855 |
| OnNormalReturn | 21 | 21 | 67,710 | 52,224 | 77.13% | 146 | 930 | 1,296 | 3,133 | 0.002567 | 0.005134 |
| AttrPrefixDispatch | 5 | 5 | 15,383 | 12,416 | 80.71% | 99 | 784 | 1,375 | 1,375 | 0.000542 | 0.001083 |
| All | 5,967 | 5,967 | 18,422,958 | 14,495,170 | 78.68% | 110,472 | 821 | 1,272 | 1,688 | 0.698937 | 1.397874 |

The provider calls ran with up to five concurrent requests, one job file at a time. The first request on each project was a singleton. The initial request order was Supervisor, Dev-6, Lektor and Celery. The journal records 5,209.71 seconds of aggregate request latency. The interval between the first recorded start and the latest start plus its latency is approximately 5,608.28 seconds. It includes gaps between launches. Percentiles use the nearest rank over request latency, excluding time before a request started.

## Spending authorization

| Account | Calls | Input | Cached | Output | Est. USD | Peak USD |
|---|---:|---:|---:|---:|---:|---:|
| Before increase | 2,653 | 4,352,690 | 2,745,061 | 139,230 | 0.467452377 | 0.665835066 |
| Retired pilot | 1,046 | 3,106,787 | 2,356,480 | 20,555 | 0.131948490 | 0.263896980 |
| S2R | 5,967 | 18,422,958 | 14,495,170 | 110,472 | 0.698936910 | 1.397873820 |
| Increment including pilot | 7,013 | 21,529,745 | 16,851,650 | 131,027 | 0.830885400 | 1.661770800 |
| All known attempts | 9,666 | 25,882,435 | 19,596,711 | 270,257 | 1.298337777 | 2.327605866 |

The new USD 50 ceiling starts after attempt 2,653. Earlier reserve-only entries do not count as calls. The retired pilot covers IDs 2,654–3,699. The replacement study begins at 3,700. After charging the new requests and pilot at peak rates, the remaining allowance is **USD 48.338229200**. Ledger estimates use the applicable time band and the provider's token counts. Provider invoices are unavailable.

Within S2R, cached input costs USD 0.043485510, uncached input USD 0.589168200 and output USD 0.066283200. Pricing all input as uncached at each request's original time band, with output held fixed, would cost USD 2.829726900. The difference is USD 2.130789990 (75.30%). The calculation reuses the recorded token counts. Each distinct request has a journal entry. A provider cache hit can include text from earlier development work.

## What the decoder retained

| Panel | Offers | Nonempty | 1 | 2 | 3 | Symbols | Abstain | Other empty | Normalized | Lookup |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 1155 | 877 | 857 | 7 | 13 | 910 | 194 | 84 | 0 | 0 |
| Lektor | 725 | 480 | 470 | 2 | 8 | 498 | 186 | 59 | 6 | 0 |
| Celery | 2057 | 1282 | 1246 | 28 | 8 | 1326 | 552 | 223 | 19 | 0 |
| Scale-3 | 3937 | 2639 | 2573 | 37 | 29 | 2734 | 932 | 366 | 25 | 0 |
| Combined | 3937 | 2639 | 2573 | 37 | 29 | 2734 | 932 | 366 | 25 | 0 |

Nonempty means at least one source-compatible target. The next three columns count response sets of each size. Other empty includes rejected sets, unknown symbols and any remaining reasons in the [decision ledger](body_scale_decisions.csv). Normalization requires a unique exact signature in a displayed menu. Its count is independent of admission.

| Panel | Batches | Scopes | Keep | Builder | Router | Sink | Wrapper | Hub | Missing |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Supervisor | 124 | 991 | 448 | 168 | 117 | 237 | 18 | 3 | 0 |
| Lektor | 126 | 1,004 | 525 | 126 | 99 | 192 | 50 | 12 | 0 |
| Celery | 328 | 2,623 | 1298 | 386 | 347 | 459 | 118 | 15 | 0 |
| Scale-3 | 578 | 4,618 | 2271 | 680 | 563 | 888 | 186 | 30 | 0 |
| Combined | 578 | 4,618 | 2271 | 680 | 563 | 888 | 186 | 30 | 0 |

Keep retains the static role. An explicit role may also agree with that role. The table measures coverage of proposed ballots, so it does not count schedule changes or observed gains.

| Contract | Tasks | Requests | Abstain | Other | Min | Median | Max | < 2,500 | 2,500–4,500 | > 4,500 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| PropertyInvocation | 1,070 | 956 | 112 | 2 | 2,655 | 3,108.5 | 4,197 | 0 | 1070 | 0 |
| ClassEnvelope | 123 | 97 | 26 | 0 | 2,547 | 3,107.0 | 3,865 | 0 | 123 | 0 |
| AttrTypeEnvelope | 144 | 42 | 102 | 0 | 2,583 | 2,977.0 | 3,574 | 0 | 144 | 0 |
| InterMethodDictMap | 89 | 26 | 63 | 0 | 2,760 | 3,086.0 | 3,785 | 0 | 89 | 0 |
| OnNormalReturn | 21 | 9 | 12 | 0 | 2,641 | 3,319.0 | 3,674 | 0 | 21 | 0 |
| AttrPrefixDispatch | 5 | 3 | 2 | 0 | 2,962 | 3,024.0 | 3,407 | 0 | 5 | 0 |

Requests in this table are proposals that ask the trusted checker to verify a contract. Prompt-size bands use actual billed input tokens for each operation. The request plan and the cost audit keep model output length separate from model input length. Repeated property verification visits and deterministic enumeration are charged to solver CPU.

## Reconciliation and replay

The private audit verified SQLite integrity and all 9,666 responses. Of these, 8,619 matched active or historical batch files, 1,046 came from the retired pilot, and 1 came from a separate smoke test. The database digest was identical before and after this audit. The public files include request and answer digests, aggregate decisions, token counts and prices. Raw prompts and response envelopes stay private.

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
