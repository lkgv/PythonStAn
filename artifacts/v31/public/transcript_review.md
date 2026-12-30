# Transcript review · 38 DeepSeek requests

These examples were selected to inspect mechanisms, including failures. They are unsuitable for estimating overall rates. Each identifier is the first 12 characters of a distinct request SHA-256 in the [cost ledger](../../api_cost_ledger.csv). The tables summarize the input, lookup evidence, final answer, deterministic check and measured client outcome. Only the final answer was evaluated. Provider reasoning, raw source bundles and private traces are excluded.

## Seven source choices

The prompt requests at most one qualified target for a masked call. One-hop evidence includes short bodies from the source index. All seven choices passed the compatibility check and matched an observed caller–callee pair missing from Target-1B. The trace cannot identify the exact expression. The final column follows the original combined native run (AO2) from the source choice to an admitted seed and a published pair. A source match alone need not give a unique native call anchor.

| Request | Caller and expression | Evidence in lookup | Answer | Admitted / published |
|---|---|---|---|---|
| 70a24c80bf28 | PyJWT.encode invokes api_jws.encode | PyJWS.encode signature | PyJWS.encode | no / no |
| 489eebbb6a30 | FanoutCache.create_tag_index invokes shard.create_tag_index | Cache method | Cache.create_tag_index | yes / no |
| 027a14e393ad | Arrow.humanize invokes locale.describe | Competing locale implementations | Locale.describe | yes / yes |
| 57a0079a5b91 | BaseForm.process invokes field.process | Competing field processors | Field.process | no / no |
| 6c5e1d031831 | CSRFTokenField.process invokes self.csrf_impl.generate_csrf_token | Base and session implementations | SessionCSRF.generate_csrf_token | yes / no |
| ed76b76b86db | furl.remove invokes self.query.remove | Different objects expose remove | Query.remove | yes / no |
| 1dae85fd7c08 | signup invokes form.save | Alternative forms | c_2ee1cb70ccd702 resolves to ProfileForm.save | yes / no |

The four admitted misses demonstrate the gap between validating an instance method and invoking a function symbol without its receiver. The original raw graph also lacked these pairs. The new method experiment keeps the original choices fixed and measures the effect of passing an explicitly open receiver. [Source receipts](selector_receipts.json) and [initial binding analysis](native_binding.csv) keep these stages separate.

## Four role requests

The batch task chooses a role for each function from its masked body. No tool lookup was requested. The admission gate accepts only named roles, then applies the native partition policy. Counts are outgoing caller–callee pairs in the original H and A runs. The pair sets also matched exactly. A changed label does not establish a changed execution.

| Request | Source in batch | Static → accepted model role | H → A outgoing pairs |
|---|---|---|---|
| 188cb17174d0 | PyJWS.encode | router → builder | 13 → 13 |
| 11614f487ef0 | Cache.check | loop → other | 6 → 6 |
| 20ee31615471 | FormMeta.__call__ | loop → builder | 5 → 5 |
| 8e3535b7c3a1 | Query.encode | loop → other | 7 → 7 |

## Nine dynamic requests

The entry-context prompt includes a marked call, symbol aliases, an entry module and related source. The bundle carries settings when present. The gate checks token membership and returns a heuristic target or abstains. The right column compares finite transfer with the complete-entry model, in target TP / FP / FN. Both generator requests belong to the same case. Count the one recovered edge once.

| Request | Evidence | Final answer after token resolution | Case score |
|---|---|---|---|
| 3426aaa56fba | D2-06 access interception inside the safe method | abstain | 1/0/0 → 1/0/0 |
| fd88a136b554 | D3-01 class decorator and wrapped invocation | abstain | 1/0/0 → 1/0/0 |
| fc7492091cf9 | D5-11 parallel probes in a comprehension | DnsProbe.check and TlsProbe.check | 0/0/2 → 2/0/0 |
| 73115f80197c | D5-12 asynchronous exit stack | abstain | 1/0/0 → 1/0/0 |
| 10ec4e705148 | D5-19 command handler | LiveHandler.execute | 0/0/1 → 1/0/0 |
| 229e32300602 | D5-19 command routing | DispatchCmd.run | same case |
| a4faf9032a6c | D6-14 two-hop guard | abstain | 1/0/0 → 1/0/0 |
| c962ebfaedb7 | D6-16 tuple class filter | abstain | 1/0/0 → 1/0/0 |
| 7be635215a9c | D8-17 high-security signer setting | HsmHardwareSigner.sign | 0/1/1 → 1/1/0 |

D8-17 is a partial success. The selected signer entered the graph. A pre-existing alternative remained. A model preference cannot by itself justify deleting that alternative.

## Fifteen normal-return requests and three repairs

The contract prompt requests aliases, builtin outer types, complete literal key sets, loop-head invariants or a guarded key lookup. The PyJWT decode requests include one-hop provider definitions. Other entries inspect their own body only. The guard checks clauses jointly against the masked syntax. Effects refer to the guarded body client. No claim rewrites the underlying native slots.

| Request | Source and evidence | Proposed answer | Check and client effect |
|---|---|---|---|
| 98f2b9296ba5 | PyJWS.decode indexes the direct result of decode_complete | conditional lookup of payload | passes jointly, rule out a missing key only on this body branch |
| 45bfce226e54 | PyJWS.decode_complete returns an immediate literal | dict and three keys | both pass, supports the previous query |
| 46a34619d368 | PyJWT.decode sees a provider returning a variable | empty | missing key remains possible |
| a5d43c8e7821 | PyJWT._get_default_options returns a literal | two facts nested in one clause | schema rejected, no proof |
| 45d4c249e38f | DiskCache args_to_key concatenates computed tuples | truncated | no proof |
| 6a0d04693f91 | Arrow.span returns floor and ceil | truncated | no proof |
| fc2b92bd5db1 | Locale._name_to_ordinal comprehension | dict | new normal outer type |
| 64399e713b21 | BaseForm.data comprehension | dict | new type, observed dict |
| a6d843b1aa20 | BaseForm.errors writes an additional entry to a dictionary | dict | new type, observed dict, no key set inferred |
| a7ef848a2f4b | furl.asdict returns a literal | dict and 12 keys | both pass, outer type already known |
| 38159a8e55ba | Command.handle_link_post returns title and content | tuple, self and post | tuple passes, two aliases rejected |
| 0ac6d90bed09 | MultiChoiceField.get_db_prep_value may convert value | self and connection | neither is entailed |
| 489d81577cd0 | SearchableManager.get_search_fields builds a list then converts it | loop list, returned self | loop fact passes, alias rejected |
| dcf7e6312813 | ContentTyped.get_content_models comprehension | list | new normal outer type |
| d3c12b32008a | split_addresses nested comprehensions | list | new normal outer type |
| 9a5115decf2b | PyJWT option dictionary with schema feedback | separate dict and key facts | two additional proofs |
| 7a0e7c16c047 | DiskCache tuple operation with incomplete-response feedback | tuple | transfer cannot prove computed concatenation |
| b7daad1442e5 | Arrow.span with incomplete-response feedback | tuple | one additional proof |

The new verifier can check high-cardinality records that the primitive sieve cannot express. The stronger [structural competitor](contracts.csv) also found every surviving DeepSeek clause. This distinction matters for the research claim. The measured improvement comes from extending the proof language and its clients. The candidate generator's unique contribution is still unproven.
