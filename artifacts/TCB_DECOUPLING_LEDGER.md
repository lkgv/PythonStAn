# Trust boundary and changes to admission

## Recovery and first v3.1 milestone

All 23 frozen paths in `scripts/frozen_manifest.json` still match their SHA-256 digests. The independent checks live in `scripts/v31/check_public.py` and `scripts/lint_tcb_boundary.py`.

| Code | Input | Permitted effect | Rejection and limitations |
|---|---|---|---|
| `untrusted_llm/routed_seed.py` | Open ports and a static menu | One heuristic target on its own unversioned call anchor | Ambiguous owner, invalid name, duplicate stamp or missing slot prevents routing |
| `tcb_core/gates/policy_v3.py` | Semantic role | Select an admitted finite partition strategy | Invalid role falls back. An independent literal-return check is limited to its indexed body |
| `frontend/semantic_index_v31.py` | Masked tree | Read-only symbol, override and writer queries | Reject annotations and duplicate modules. The original menu lock keeps start-coordinate collisions for comparability. New lookups use full source spans |
| `untrusted_llm/investigate_v31.py` | Scope, imports, call expression and up to 20 candidate names plus source lookups | Offer one symbol ID or abstain | A foreign ID is rejected. The model cannot edit the symbol table |
| `tcb_core/gates/calls_v31.py` | AST call, candidate and same-snapshot symbol table | After origin, spelling, binding, receiver and shape checks, add only V_H with an unresolved dispatch port | Unsupported star expansion, opaque decorator, ambiguous or foreign symbols and a closed shield fail admission. Unknown receiver type leaves feasibility unresolved |
| `untrusted_llm/native_links_v31.py` | Pre-scoring receipts, open IR calls and current symbols | Match the complete source span and require a unique open target anchor before the existing symbol gate. Share a fixed cap with the static fallback | A passing record may be ignored downstream if already present. No model can force solver publication |
| `clients_and_eval/three_valued_reachability_client.py` and `withdraw_v31.py` | IR uses, implicit language protocols and conservative successor closure | Change only CERTIFIED_UNREACHABLE to OPEN_GUARDED_UNKNOWN | No added positive verdict. The baseline switch exists for paired diagnostic runs. This is an empirical reduction of missed entry points, without a complete model of Python |
| `benchmark/pydysem/evaluate_pydysem.py` | Immutable trigger-local filename | Memoize normalized filenames inside one validation subprocess | No score definition or timeout change |

### Scope of authority

The additive client is a separate projection of heuristic suggestions. It never mutates the native solver. Its conservative line shield suppresses proposals on lines with an exact-tagged export even if the matched expression is nested. Its proposals are ineligible for negative-reachability certificates. Trace membership is available only to scoring and diagnostic sampling after the menu lock.

The provider runs in its own process with an explicit live flag. Source acquisition runs through a separate opt-in Git bootstrap and verified blob import. Neither is imported by the trusted analyzer. The request journal and raw answers stay local. The published ledger contains provider-reported usage, request hashes and conservative spending bounds.

## Milestone 2 · Bounded single-invocation transfer

The new finite domain, operations and transfer in `pythonstan/tcb_core/gates/finite*_v31.py` take only source files, an entry and a fuel limit. They have no provider, score or observation input. Proof traces are diagnostic outputs. A stored trace alone is never a certificate for a later run. Calling `prove` re-parses and re-checks source, including the import closure, and returns no proof if an assumption fails. The runner uses the returned proof in the same invocation.

Only call edges between proved callers and project functions are specialized. The caller must have actually been visited by the abstract transfer. Unvisited scopes and external edges retain their baseline exports. Unreached functions in loaded modules are recorded for this entry only. No global negative verdict follows. Unknown effects invalidate the entire proof. No model output can select a branch, overwrite a value or manufacture an exact fact here.

## Milestone 3 · External cues and resource accounting

* `frontend/config_cues_v31.py` parses bounded configuration data without importing a project. Unknown YAML tags, aliases, comments and invalid files confer no authority. No configuration literal becomes an exact proof.
* `tcb_core/gates/reflect_v31.py` rejects foreign sites and incompatible call shapes. A registration decorator is recognized only as a syntactic compatibility witness. No effect, alias or callee identity follows from it. The gate returns V_H with an unresolved boundary.
* `untrusted_llm/dispatch_v31.py` and `entry_prompt_v31.py` operate on the same locked open sites and exclude anchors with nonempty closed native support. Omissions and abstentions cannot delete an existing edge. Both static and model runs have the same masked option sets.
* `untrusted_llm/native_links_v31.py` deduplicates two source spellings only if the symbol index resolves both to the same atom. Two different identities remain inadmissible.
* `tcb_core/orchestrator.py` is explicitly outside the 23 frozen hashes. The optional CPU limit and separate telemetry event do not change any transfer or gate. With the option omitted the original limits and events are retained. A budget cutoff cannot certify absence.

## Milestone 4 · Guarded normal-return facts

| Component | Evidence | Permitted effect | Failure behavior |
|---|---|---|---|
| contracts_v31 | Masked bodies and optional static one-hop lookup | Propose a finite list of untrusted clauses | Reject invalid shape and truncated output, deduplicate identical clauses |
| claims_v31 | Body syntax, lexical level, literal keys, source line | Admit the grammar to proof search | Ambiguous scope or unsupported syntax supplies no evidence |
| houdini_v31 | Entry and back-edge entailment, normal result, other retained contracts | Remove failed hypotheses until stable | A later deletion forces rechecking all consumers |
| normal_contracts_v31 | Recomputed proof on the indexed body | Answer guarded normal-type, identity and missing-key queries | Open dispatch and unknown targets retain the possibility of failure |

All 23 original frozen files remain byte-identical. The new client never merges untrusted facts into native solver storage. It returns exact outer types only under the stated normal-body precondition. A graph match is used solely for evaluation. The full semantic scope and exclusions are documented in the blueprint.

## M5 · Ordinary methods and guarded publication

| Interface | Evidence available to the checker | Permitted effect | Failure path |
|---|---|---|---|
| native_links_v31 | The same ranked source slot and proposed symbol as in plain mode | Request a method check | No receiver or fact comes from the proposer |
| orchestrator._seed and bound_v31 | Current anchor with open port, unique attribute definition, undecorated owner method, argument plan and original receiver | Add heuristic bound method and open ports only | Count a rejected proposal without backfilling it |
| type_inference_client._TypeLookup.record | Existing value, exact provenance and caller coverage | Keep types and withdraw unsupported closure | Retain the open result even if there are no explicit ports |

The last two changes touch existing, non-frozen native modules. The method adapter is opt-in. The more conservative type publication is the default. No frozen hash changed. The type fix does not remove existing heuristic edges. The status of call-graph export and the status of type closure are separate observations.

## M6 · Snapshot input, explicit exceptions and one-bit entry views

| Check | Accepted evidence | Effect | Refusal |
|---|---|---|---|
| finite_inputs_v31 | A literal sibling read through the standard Path binding with fixed UTF-8, bounded regular data and matching bytes | Extend the source digest with each input digest | Abort on aliases, traversal, unsupported data, shadowing or mutation |
| finite_control_v31 | Restricted plain exception hierarchies, explicit raises, one definition-checked async context manager path | Explore the first matching handler | Checker failures cannot be handled by the project |
| finite_extended_v31 | Closed single invocation, bounded arguments, source-only imports, recognized class construction | Emit function calls and allocations as separate event kinds | Discard the complete specialization if a step is unsupported |
| entry_events_v31 | Fresh proof from the given source snapshot | Project proven invocations and class constructions separately | Return the input graph unchanged |
| entry_context_v31 | Settled revision, exact call anchor, unambiguous target, complete plan and supported operands | Join only proved inputs in a conditional view | Preserve the unsplit state, including its ports, for every other call |

The event consumer and the entry consumer are independent. Neither changes raw graph storage. The original 23 frozen digests are unchanged.

## M9 · Total resolution of standard-library hook names

A flow-insensitive attribute map can include a back edge when Python rebinds a local through one of its own attributes. The earlier recursive resolver could fail before the global points-to solver received its first constraints. Both MoviePy mask operations reproduced this failure on public source revision `858bb81f`. A three-line program suffices to reproduce it without any project dependency.

The only native change is in `tcb_core/global_base/async_stdlib_hooks.py`. The resolver still gives the local import priority, followed by the module import, the local definition and the module definition. After one alias substitution, a step either recognizes that root, stops on an unknown base, or follows a single attribute load. Now a local set tracks the visited names and the field names accumulate in a stack. Popping a field uses the original project-marker rule. The binding, load map, module and alias table are fixed during this read-only query. Revisiting a name therefore repeats its entire remaining search and cannot reach a new root. The resolver returns unknown in that case. The number of distinct names bounds the walk. Induction on the remaining field count proves the same output for every previously terminating chain.

There is no new admission path. Unknown hooks contribute no invented target, type, protocol, or negative conclusion. Ordinary dispatch continues through the existing constraints. The native regression requires both the call-target anchor and the return site to retain open ports, with both exact and heuristic supports empty. The change bypasses no gate and grants no authority to untrusted code.

The blinded study began from the earlier implementation. Its processes retain that implementation. Independent construction on both revisions compares the source digest and the ordered global constraints, atoms, slots and ports for the six masked project trees under the H configuration. This checks the inputs to global solving, separately from final publication equality and runtime. The two optional legacy fixture tests still require their original, independently staged provenance.

## Milestone 10 · A soundness fix for chained assignment

The only trusted implementation change is in `tcb_core/gates/houdini_v31.py`. The old structural transfer could treat a mutable display as unchanged after an earlier store in the same assignment. A later unpack now kills every syntactically bound name. A simple name still receives the original value's object identity or builtin outer kind. Storing a name never retains a key-set certificate. The first target may use the original literal rule. This narrows admitted facts without adding authority to the provider. The independent client continues to recheck proposed facts against the current syntax. Native dataflow, untrusted decisions and all 23 manifest entries are unchanged.

## Milestone 11 · Checking every input file and masked call location

The production source digest continues to bind the source choices to the files the selector can see. A separate file manifest covers test modules used by the native solver. The two digests have different roles. The additional scripts compare file inventories, parse already-masked sources and map source coordinates to instruction identifiers. An exact instruction match is evidence of location alone. The independent open-anchor and signature checks still decide admission. An enclosing generator or nested comprehension never provides an inferred target. All trusted analyzer code and all 23 frozen paths are unchanged.

## Milestone 12 · What the type safety guard costs

These measurements exercise the existing guarded projection in `clients_and_eval/type_inference_client.py`. The old view is constructed only by the measurement script. It cannot flow back to the native store, gate or current publication. The supplemental receipts identify the observed counterexamples and all records that lost certification. No type-set extension, invented exact atom or erased boundary is involved. The cross-arm check compares both sites and evidence. The solver and all frozen paths remain unchanged.

## Milestone 13 · One project-wide decorator check per build

The trusted construction change is confined to global_base/constraint_builder.py and global_base/constraints_decorators.py. During one build the symbol index is immutable. The functools check reads only that index. It takes no mutable slot, atom or method lookup decision as input. Every use in a build therefore returns the same Boolean. Reusing that value within this frame preserves every predicate result, allocation order and emitted constraint. The boolean never resides in an inter-build cache. Standalone decorator planning still performs a scan, and passing an evidence object to a different index causes a fresh check. The evidence is created from the native index and never decoded from model input. Regression tests check changed and shadowed modules, nested decorators, reflective writes, cross-index calls and later rebuilds. The 23 original frozen hashes are unchanged.

## Milestone 14 · What a nested dictionary proof can establish

The new read-only client constructs shapes only by re-running joint verification over the indexed syntax. A projection is an implication about an identified body at normal return, subject to every dispatch listed in its conclusion. A syntactic suggestion, runtime example or stored result cannot establish that premise. The client refuses ambiguous depth, invalid locations, missing shapes, inconsistent target sets and unchecked alternatives. No result can feed back into a fixed point, remove a port, or turn a heuristic decision into an exact edge. The 23 frozen files and the matched designs are unchanged. The separate scripts run pinned test code without network access and consume only shape evidence after proof generation.

## Milestone 15 · Do additional call edges help a caller reach the right code?

All new code is in evaluation scripts. Direct observations determine the evaluation query set after the native runs conclude. The operator closes a graph only for this client. It removes no native target, rewrites no evidence and never classifies a caller as dead. The exact-supported column is a stricter population of graph paths. The four views of overlap, individually witnessed edges, Exact provenance and endpoints outside the trace graph must remain distinct. Single-edge edits affect only copies used for evaluation. Both source judgments and native classifications remain fixed.

## Milestone 16 · Can we skip requests that admission must reject?

Move rejection into the untrusted request builder as a cost optimization. Neither the native adapter nor the trusted admission rule changes. For a site on the protected line, the original adapter always rejects the proposal before symbol insertion. For every other site, scheduling, prompt content and the stored answer remain unchanged. The adapter iterates sorted successful lookups, then runs the same fallback on the remaining anchors. Lookup, method set, fallback flag and cap agree for all six projects under three receiver modes. Consultation counters intentionally differ. The rule only withholds a request. It cannot close a call, assign a type, delete a candidate from the static graph or create a proof. The original line shield can suppress a different expression sharing that line. Experimental singleton policies do not inherit the equivalence claim.

## Milestone 17 · When a better direct call has no new downstream effect

This experiment changes one proposed source symbol before native admission or removes one request for receiver binding. A verified method is installed with heuristic provenance and an open port. The check for an eligible symbol, the IR gate, solver and client remain unchanged. No observed edge influences the solver. The same public receiver requests and source hashes are reused. The counterfactual graph comparison never creates a proof, suppresses a solver target or populates a type.

## Milestone 18 · Arrow recovers 29 observed pairs when the query list changes

The Arrow routing probe inspects the existing native scheduler and changes only which local query identities reach the existing queue. Matching consumes stable descriptors and reuses the destination solver's own verified objects. The original query pool, selected pool, pre-query raw state, intermediate raw changes, and public graph are recorded separately. No value, slot ID from a foreign solver, formula or new target is admitted by the measurement. All proof, publication and negative-reachability rules remain in place. This experiment has no effect on the default queue.

## Milestone 19 · Three receiver checks change the value of one Furl answer

The experimental adapter only omits optional binding requests for verified proposals in the three Furl setters. The four independent switches vary one source decision and three requests for existing native binding. No native inference, withdrawal or proof rule changes. The supported-graph projection uses execution labels after solver publication, and cannot nominate, score or validate a solver candidate. Public evidence includes hashes and changed static type rows only. Replaying the analysis needs no API call. R10 retained no negative verdicts in these trials and dynamic types were unavailable.

## Milestone 20 · Recover safely when an HTTP error body times out

Changes confined to the live adapter, a stream helper and tests. The helper receives streams from the existing HTTP boundary. It opens no connection and imports no transport. The adapter reports a bounded status on failed diagnostic reads. Failure cannot populate the prompt cache. Protocol exceptions on the success stream fail the request without an additional retry. No verification rule, native semantics, campaign monetary reservation, original cache entry or frozen-file allowance changed. The transport regression probe uses in-memory streams and a private SQLite database.

## Milestone 21 · Fix the comparison before filling the DeepSeek cache gaps

The rebuilt tree uses original masked source digests and a production-module predicate. The source query planner uses this tree, its new graph and the old ledger prefix to avoid repeat billing. Its output is local. The public schedule contains opaque identifiers, counts and hashes. No request text is published. This change introduces no network path and changes no solver rule. The original 1,410-attempt prefix and the $30 prior reservation remain fixed.

## Milestone 22 · A receiver check raises the DeepSeek advantage from 4 to 18 observed pairs

No additional TCB power was granted. Role overrides and local refinement were disabled for all 36 global runs. A native gate determines whether to bind an existing instance or a class representative. The model cannot supply a receiver or change exact support. Every raw emission at an admitted source statement for the chosen target under the coarse rule carried HeuristicSeed only. Exact edge rows matched across all six treatments. Open calls and the absence of retained negative decisions remain limitations. The separately authorized follow-up used the existing isolated provider, the masked sources and a finite schedule fixed before collection. Only hashes, counts, static changes and limited admission records are public.

## Milestone 23 · Checking individual calls recovers 20 witnessed pairs and exposes a scoring error

The experimental admission filter sees the settled native inventory outside the selector. It only permits a previously line-blocked proposal at an unambiguous open expression after fail-closed checks on native state, anchor, exact atoms and exact edges. The ordinary signature, receiver and symbol checks remain authoritative. All accepted evidence has heuristic provenance. The nested diagnostic can only withhold already verified receipts. It cannot promote provenance or close a port. Exact edge row sets and closed typed rows agree with each reference in both views. The 23 protected files and default policy are unchanged.

## Milestone 24 · VerifyGate identifies which expression supplied a dictionary value

The new trusted module `pythonstan/tcb_core/gates/registry_v31.py` derives path-indexed dictionary cases from masked ASTs. It cannot import a provider or evaluate project code. The new `registry_lookup_v31.py` client rechecks whole cases, coverage and premises. It preserves unknown on incomplete proposals, possible mutation, unknown dispatch and missing branch evidence for a path-specific claim. The proposal module has no ability to set an origin, type, target or reachability verdict. Added annotations on the shared lexical walk, private-name test and body identity functions leave their behavior unchanged. The 23 protected files, native worklist and default solver outputs are unchanged.

## Milestone 25 · VerifyGate accepts both PyJWT paths from DeepSeek and rejects one Mezzanine result

No trusted module changed. The post-hoc simplifier can only submit a fresh field map. It cannot discharge coverage or discard a required branch from the structural proof. Both experiments call the same fresh normal-return verifier and read the same sealed source snapshot. The offline public checks independently reconstruct admission from path labels and field digests. Private cache verification happens only on the local research tree.

## Milestone 26 · One test-side proposal recovers four production pairs in Furl

Reordering uses only earlier caller and menu information. It cannot change the native symbol gate, mint a target, install an exact fact, raise the 200 cap or consult measured edges. Every Furl exchange checks both changed endpoints are test callers, replays all unaffected slots and checks source identity. The stable and fixed-position comparisons verify the accepted set. The public ledger distinguishes additional route inspection from additional admissions. Both selectors retained all closed and exact rows. Each reordered call-guard panel checked 1,212 exit and 1,284 closed sites without a flag and emitted zero negatives. The Furl exchanges themselves had zero checked exit and closed sites, so give no incremental evidence on those two properties.

## Milestone 27 · Seven library methods lose their only observed callers when tests are removed

Only masked source is available at decision time. Fresh and fixed offers are separate controls. Changed request identities cannot claim an earlier reply. Primary scoring rechecks all six file inventories, unscored seals, native outputs, reused solve identities and every pair of compared endpoints. Only the phase after sealing can inspect execution. All seven challenged negatives are retained. The distinct outside-caller sensitivity analysis can withdraw an unsupported negative but is excluded from this study. No production classifier, trusted file or certified status is changed by this comparison.

## Milestone 28 · What a library can still say about unreachable methods

Added an opt-in library reachability client and no change to any of the 23 frozen files. A single settled output supplies the original graph, lexical callables and roots. Hypothetical callers are inputs to separate reachability checks only. The output can discharge a negative to unknown, never issue a new negative or promote any verdict to positive. The broadest policy retains earlier withdrawals even if a larger root set changes the provider result. The surface omits local functions and unrecognized owners. Neither it nor a lack of trace evidence certifies completeness.

## Milestone 29 · DeepSeek gains 39 observed pairs on the complete stripped-tree schedule

All comparisons join labels only after sealing the publication. Each reused run has to agree on intervention inventory, accepted calls, graph, types, raw calls, receiver evidence, checks and library tables. The mixed conditions keep all answers inside the recorded admission lists. Fingerprints of the exact tuple multisets agree across all treatments within each project. One closed-type replacement in Arrow survives the per-coordinate check. No solver changes, no new network calls and no unfreeze.

## Milestone 30 · Restore the standard-library inventory and cut offline replay CPU by 92%

No change to solver rules or the frozen files. The stdlib loader recovered one omitted module from the original reviewed source. Its path and bytes are both checked on export. Before replay, the original frozen manifest and the complete standard-library stub inventory are validated. The PyCG diagnostic fallback is scoped to the packaged archive and receipt paths. It rejects changes to the pinned index, cohort bytes, project population, match counts and membership. It supplies no solver facts and consumes no provider credentials.

## Milestone 31 · Separate the CPU deadline from the choice of 200 local queries

The first experiment reads earlier results from before the type publication guard. Its witnesses are diagnostic and do not certify safe publication. The second controls the membership of one Arrow refinement queue and preserves the target arm's own statements, proofs, revision and proposal receipts. Both follow-up analyses run after publication. No solver implementation or acceptance boundary changes.

## Milestone 32 · Trace Furl’s apparent production gains to a test constructor and a redundant route

The two-slot intervention omits already verified admissions, preserves budget charges and leaves the semantic gates intact. Changes to test entry and to a shared receiver request are experimental controls. Evidence in the final heuristic projection cannot certify a raw solver edge, exact dispatch or independence from test files. No new authority is assigned to any model output.

## Milestone 33 · Recover two implicit property calls on DynMicro-160

Descriptor specialization is opt-in and entry-specific. The earlier base interpreter now types the frame, call, state, callback and result interfaces. The control class inherits the same machine explicitly. Refusal preserves caller-provided edges. The new checker requires an unshadowed property, an ordinary body and a unique registered accessor. It rejects unknown effects, metaclass resolution hooks, inheritance outside the stated fragment, class mutation and partial invocations. It rechecks the source digest before publishing. The client provides no project-wide negatives or additional solver authority. Proof obligations are in descriptor_design.md. No changes to the original 23 frozen files.

## Milestone 34 · Recover property reads that depend on a spurious recursive call

The conditional view reads a settled publication and emits only heuristic alternatives. Directly observing a pair does not prove its receiver, target expression, class identity or descriptor behavior. The view supplies no facts to the solver and cannot close an input, infer an entry point or justify a negative. All 24 recursive comparisons report zero observed false silences, normal-exit flags or closed-type violations. These are finite checks. No trusted implementation changed.

## Milestone 35 · Which Python frames account for the five remaining misses?

Only the optional observation commands execute the bundled public examples. The default offline path checks stored evidence, normalized paths, per-case inputs and source digests. Sidecars and frames remain evaluation data. The solver, static client and dynamic scoring rules stay unchanged. Matching two CPython versions and the supplied finite triggers establishes reproducibility for these runs. It provides no all-version or all-input guarantee.

## Milestone 36 · Account for scheduled bodies without erasing their direct callers

Only the optional client looks at source and existing pairs. It preserves the original graph and returns proposed ancestors separately. No transfer changes the trusted code, a settled graph, the evaluator or any certificate. Local bindings and incomplete scheduling semantics limit coverage. Conditional edges can still be absent at runtime. Direct calls and task owners are distinct evidence and cannot safely be interchanged for a negative decision.

## Milestone 37 · Make the conditional getter view available to clients

The new client reads a current settled publication. Every additional edge is heuristic. No new slot is written, and an existing line edge cannot be relabeled. A torn or missing publication is refused. Existing consumers retain their imports from the experimental module through a small compatibility layer.

The method adapter now checks its narrow solver and symbol-index interfaces through structural protocols. Unqualified names, absent signatures, missing class owners and ambiguous definitions fail closed. Argument binding still rejects star expansions before building its plan. This work does not promote a heuristic atom, change a frozen file or add an untrusted callback to the solver.

## Milestone 38 · Prove return tuple widths and trace individual positions

The new tuple checker accepts an exact module snapshot, declaration line, qualified body and at most two fixed Boolean formal values. It rejects unknown or rewritten guards, namespace access, private bindings with possible name mangling, nested or suspended scopes, unsupported carriers, uncertain widths and unproved termination of the outer sequence by return or raise. Terminality describes how control can leave that sequence. It never proves that execution actually terminates. It conservatively includes returns in loops, handlers and context managers and never infers a mandatory return from a with statement alone.

A certificate records the precise Boolean and body premises and separate source spans for all exit rows and member expressions. The relation client exposes only conditional provenance. It never proves receiver identity, keyword binding, feasibility, absence of callbacks, or the runtime value of a nonliteral expression. A field exclusion is asserted only when each row has a literal None in one of the two positions and both positions can separately lack such a literal. No heuristic changes a native type, open port, call edge or reachability verdict. External mutation of frames or indexed code is outside the contract. No change to the 23 frozen files.

## Milestone 39 · Check five DeepSeek proposals against the static rule and caller defaults

The optional stress test supplies arbitrary defaults only to the pinned masked DiskCache implementation in fresh temporary directories. No dynamic result, proposal or reference row can add a native edge. Each concrete width was submitted through the same M38 checker with no extra assumptions. Neither the detector nor the verified client has changed. All trust decisions still require a matched body and proved result under actual caller premises. A rejected claim does not imply a counterexample without a separate witness. All three had such witnesses here. Public replay uses derived fields, digests and structured observations. Raw prompts, responses, provider identifiers, cache databases and benchmark sources remain private.

## Milestone 40 · Trace four normal returns across two DiskCache modules

New opt-in gates fallback_v31 and sentinel_v31 share M38's masked body identity, syntax and normal-exit checks. They establish a guarded union of an unchanged formal and fixed displays, then check a consumer assignment and identity guard. The solver, exported graph and normal-exit liveness verdicts are untouched. A support chain holds only for the identified code with direct argument binding, actual Boolean values at entry, a normal result and stable identity at the two sentinel reads. A declared default or a spelling cannot independently establish runtime binding. No arbitrary frame editing, code substitution or external mutation of interpreter internals is modeled. Rebinding an ordinary module global is possible and explicitly tested as a failed premise.

The client removes unsupported propositions simultaneously until stable. Every surviving fact also passes standalone rederivation. A caller result can point at a call expression without establishing the target behind it. The dynamically observed premise violations are deliberately outside the theorem. The separately scheduled model may propose only a formal name and width. No submitted name, width, evidence record or observed return directly creates solver authority.

## Milestone 41 · Check one repair round and audit repeated DeepSeek inputs

No trusted or provider change. The comparison checks structurally validated requests and the exact frozen ledger prefix. For each actual proposal the private scorer independently rederives the disjunctive certificate and matches its digest to the static scan. All four outcomes are explicit abstentions with no admitted proof. Public replay reconciles derived states against numeric controls, content equality against digests, and target equality against previously published selector records. It requires neither SQLite nor provider access. The reporting code never exposes raw prompts, billing credentials, response identifiers or provider reasoning. Treat the 1,456 distinct visible inputs as an audit of repetition, without claiming statistical independence.

## Milestone 42 · Six-project statistical progress report

Documentation only. Provisional runtime checks have no effect on solver decisions, training, selection, certificate validation or release eligibility. No trusted code changed.

## Milestone 43 · Two independent observations of runtime types across Dev-6

Separate test processes run from verified public sources with temporary dependencies, cleared environment, isolated namespaces, a private output folder and no network. No data is passed to the selector, solver or type publisher. The audit verifies historical type digests before reporting new observations. A new diagnostic score cannot alter a prior result. No trusted solver file changed.

## Milestone 44 · Class identity at every Mezzanine discrepancy

Observational follow-up only. The additional collector reads the actual type MRO using the built-in descriptor and compares by identity. The data cannot be fed back into the solver or used as a blanket exception for a type with a particular name. No change to inclusion logic, publication rules or trusted code.

## Milestone 45 · Direct runtime checks at all 366 scheduled call expressions

Only the evaluation path changed. Recovered masked coordinates are checked against a pinned source tree and reconstructed annotation-free syntax. Both monitoring and profiling collect direct entries in independent processes without network access. No new use of traces, calls or scores in scheduling or trusted reasoning.

## Milestone 46 · Which locale implementations can an Arrow call reach?

A separate, isolated observer ran the unchanged pinned library and the directed input grid. No benchmark test, source menu, inferred edge or trusted decision changed. No model request.

## Milestone 47 · What finishing the selected solver queue actually recovers

Budget-only extension of an existing local CPU diagnostic. Source, selected choices and admission receipts remain fixed. No additional provider work, policy update or trusted solver edit. Earlier defects remain in the measurements. A completed selected queue provides no evidence that all possible statements were scheduled.

## Milestone 48 · How much value remains after breaking static ties by inheritance?

Tie votes have exactly the existing untrusted source-placement interface and cannot certify a receiver, reject a feasible target or add an exact fact. The selector reads candidate names, scores, shield flags and source, with no runtime records or provider output. Both existing rules and the new one are compared after the solves. Fresh solves and observations reused from S2 are explicitly distinguished. No trusted code or model requests.

## Milestone 49 · Replace the analyzer freeze with executable provenance checks

Charter stage M42, part 1. Removed the twelve analyzer digests. Retained every original golden digest, prohibited extra locked paths, set both monoliths to editable, and made a missing manifest or law suite fatal at the repository root. The static scanner checks that the law suite is present. Public replay executes it with assertions enabled. No golden assertion, admission rule, benchmark filter or layer permission changed. The previous 23-file claims describe the revisions on which those claims were measured.

## Milestone 50 · Bind descriptor and protocol arguments before propagating results

Native binding is a language rule. A descriptor must be unambiguously declared and an unshadowed decorator application must agree with the raw definition. An unresolved decorated method stays open. MethodAdmission now rejects a bare method proposal aimed at a call anchor before argument binding. The historical negative control in replay_binding checks this earlier refusal, including an empty heuristic kind, an open anchor and zero activations. The seen and representative controls still exercise distinct paths. No model suggested a closed fact. The class observer uses CPython type descriptors and the actual module binding in a separate process. Local class matches are qualified lexical checks, distinct from direct module object identity. No benchmark names or trace data were added to the solver.

The S9 and PyDySem release gates also referenced the retired source hashes. G02 now verifies the eleven golden digests and runs all five algebraic laws from the installed project. Its legacy Python import remains available. The S9 test checks both counts, a missing manifest entry and a modified copy of a real golden probe. All original golden files are unchanged.

## Milestone 51 · Quarantine conditional arguments and returns on the native worklist

FixpointPlan accepts immutable names and enums. No callback can supply a fact or certificate. The native admission gate derives the bound atom, checks the live open frame, and preserves the unresolved port. Model evidence cannot create a clean result. Versioned storage is lexical. There is no copying of global writes, closure cells, heap stores, or suspension state. The canonical query joins active peers and reports their contribution to dependency tracking. The public type client consults the corresponding result slot before considering merged return summaries. Unsupported frame shapes keep the previous unsplit graph.

The option inventory grows from 34 to 35. A production differential toggles only the provenance split and measures closure of the independent integer result across a relay and a hub. All prior option probes remain in place.

## Milestone 52 · Recover repository symbols outside the menu and respect explicit abstention

The analyzer builds the declaration index from the session's AST and source hashes. It repeats membership and compatibility checks on grouped choices. A caller cannot smuggle in a method by manipulating the ranked order, a tool result, an arbitrary label, or the untrusted index. Accepted receipts follow the existing bound dispatch gate. Lack of a compatible target never authorizes a negative proof.

## Milestone 53 · Write certified normal results back into the native fixpoint

The trusted gate rebuilds the source index from the compilation. It refuses incomplete, ambiguous or tampered input. A proposal cannot designate an atom, a slot or a certificate. Only independently reconstructed exact atoms may enter the store. Negative information requires a complete frame with no heuristic support, competing owner or pre-existing base fact. The store never removes a heuristic fact to justify a closure. Dependency mismatch or budget exhaustion triggers DRed and rederivation. Source identity is rechecked on current publication.

## Milestone 54 · Prove bounded reflective dispatch and preserve independent positive support

The native solver never promotes an operand based on frame support. Heuristic-only dispatch remains conditional. DRed clears support. Reflective proposals carry qualified names only. The gate checks the receiver atom, actual builtin, declaration identity, search order and known writes. A guessed subset is refused. An additive effect cannot suppress an unknown alternative. No changes to the golden probes.

## Milestone 55 · Check fresh initialization, explicit registration and strong reads

The verifier checks object identity at an actual constructor site, source-level writes, ordinary methods, unambiguous fields, positional argument correspondence, bounded initializer depth and absence of an intervening escape. A role or contract only schedules the check. For a method-internal dispatch the checker may add positive support for a specific receiver without closing unrelated callers. No assumption of global heap uniqueness is made.

## Milestone 56 · Close project-class alternatives and propagate checked normal guards

All class members are reconstructed from project definitions and current allocation evidence. A self-supporting cycle cannot invent a value. An ordinary method or function must satisfy Python argument binding before a normal result is admitted. The checker requires a canonical builtin, exact inputs and dominating normal branch for filtering. It never declares a failure exit dead just because no supported value survives.

## Milestone 57 · Prove receiver types separately from whole-project caller closure

A current, settled type projection reconstructs receiver evidence. It cannot authorize a new atom, delete a port, certify a negative, or affect the global caller-closure table. It refuses aliasing, reflective access in the declaration module, class escape, unbound invocation, rebinding, heuristics and matching unaccounted uses. This rule is only active for the explicit fixpoint plan. The older type projection remains available for matched diagnostics.

## Milestone 58 · Add an isolated single-layer control with exact proposal matching

The ablation lives under scripts/v31 only. It never gives an untrusted caller mutation rights, a new production option, or a path around the production admission gate. The recorder scopes the experimental hook to a dedicated interpreter and one solve. The altered join and one-frame routing live on that solver instance. The control is unsuitable for deployment or safety claims.

## Milestone 59 · Seal 630 source-only review sites and a shared advisory protocol

Directory receipts only name hypotheses. New prompt tests reject partial, duplicate and extra keys, unexpected tool calls, excessive inputs and evaluation markers. The two independent charge ceilings use the same serial reservation. The clean M58 suite passed 4,825 tests with two externally dependent skips and all 468 files passed the boundary check. The prompt change passed 521 focused tests, including 13 new checks, and the added module passed the boundary check.

## Milestone 60 · Report native solver gains and the exact coordinates still open

All 12 accepted CPython captures agree with the historical outcome counts. Eleven projected digests match exactly. The Mezzanine monitor digest differs. Both lexical Furl test-class flags survive on the strict rule. The underlying M57 snapshot is unchanged. The measurement script rechecks the historical table and set bounds and publishes aggregate receipts only.

## Milestone 61 · Lock the integrated comparison and retain the calibration calls

All 820 IDs bind the provider name and canonical job payload. Each nonlocal request includes at least one additional qualified scope. Only the solver can promote a name to a certificate. No reference pairs, outcome masks, fixture bodies or recorded calls enter the payload. The 22 focused tests passed. The journal and 1,503 batch receipts agree, plus one separately recorded smoke response.

## Milestone 62 · Resolve two test-local classes with paired file evidence

Only the independent observer and inclusion identity test change. A local spelling needs the active frame's exact module globals, the pinned file, the identical class binding, a unique class code constant and a method using its actual code. No blanket name-prefix or metaclass exception was added. All six focused tests passed. Both prior and new comparison hashes and the predictions are retained. This changes neither solver closure nor export.

## Milestone 63 · Trace and recover four Furl hits without changing frame quarantine

Skip unbound fallback candidates in the proposal layer before consuming the shared 200-atom budget. No receiver is manufactured. No negative is replaced. Methods with valid source receipts and every surviving nomination must still clear the ordinary trusted gate. The original order and rules remain available for the historical arm. Both changed advisory modules passed boundary checks. The 42 tests cover the cap, binding, abstention, mixed and dormant frames. Pilot production totals are 903 hits, 2,721 exported pairs and 759 exact hits. All-file totals are 2,999 hits, 7,019 exported and 2,635 exact. Mezzanine accounts for all 25 new unmatched production pairs. Furl supplied 24 new witnessed pairs, WTForms one. No production or all-file hits were lost relative to M57.

## Milestone 64 · Retain class-body bindings and propagate conditional protocol receivers

The calling convention of a class-body copy is attached to its underlying declaration. An ambiguous guarded definition is eligible for speculative protocol dispatch only when all competing writers are plain methods. Each real child scope receives the actual receiver. A negative local-refinement test showed that the exporter could otherwise report exact support in a speculative-only frame. Projection now honors independent entry support and preserves the raw layer. Six changed modules pass the boundary audit. All 547 soundness and golden probes pass, including both global and locally refined tests. The change does not close escaped library formals.

## Milestone 65 · Carry certified receiver facts through native dispatch to the client

Only a checked producer may authorize a consumer. Link one confined use chain in the matching version through unambiguous copies or a single member lookup. Recheck allocation, ordinary class lineage, method ownership and argument binding. Treat an instance as callable only at the checked site. Preserve unrelated hypotheses and all uncertainty ports. Structural dependencies schedule rederivation and withdrawal removes the use index with the certificate. Direct support does not authorize pruning in a conditional frame. All four analyzer files passed boundary checks. Tests include late invalidation, dynamic mutation, bad call shapes, alias replacement and decorated methods. All 589 soundness and golden probes passed.

## Milestone 66 · Verify production symbol coverage before resuming the fixed panel

Lookup uses an independent ancestry table for nested names and unique static exports through `__all__`. It never imports the project. Dynamic, conflicting or cyclical re-exports add no targets. The ranking graph and trusted dispatch proof stay separate. The 29 focused tests and both frontend boundary checks passed. The M61 panel re-creation verified byte-identical request IDs and order.

## Milestone 67 · Seal the coupled DeepSeek panel

Only the offline experimental adapter reads these decisions. Each normalized row binds to the canonical prompt and the content digest. Schema checks grant no authority to publish supported edges or silence unknown code. The cost and cache audit reconcile the public receipts to the private store. Eight offline tests cover the envelope, token totals, dollar estimate, unique requests and replay. Raw replies, provider secrets and the database stay outside the branch.

## Milestone 68 · Separate guarded fallback proofs from supported calls

The CallerSentinel request contains only a formal, caller, position and sentinel name. Source reconstruction cannot supply native locations. A separate trusted step rebinds the matching IR call, tests local identity stability, verifies both bodies, requires ordinary constructor evidence and delegates the write to the existing provenance and invalidation path. A global variable, wrong tuple position, changed argument, generator, ambiguous target or omitted Boolean assumption cannot discharge this rule. The four edited trusted files passed boundary checks. The paired probes use the usual test runner and no model.

## Milestone 69 · Freeze the nine coupled arms and the micro panel

The optional adapter for reflection reuses the existing source-identity, configuration, call-form and arity checks. It can only retry a singleton through that gate. No multi-target exception or certificate is added. Every reviewed negative reserves its original coordinate. The independent real-response audit requires one ledger entry per panel row. No raw provider response, cache, task secret, trace or test oracle enters the solver. Only immutable normalized advice and the program are used.

## Milestone 70 · Complete the 1,440 paired micro sessions

Added a scope argument to the research verdict recorder, isolated the unchanged instrumentation for treatment inputs and implemented post-solve reporting. No change to the trusted core or evidence accepted for exact support. Type, withdrawal and assumption checks remain separate. Eleven focused tests exercise omission, pair corruption, collapsed-state pollution, invisible churn, denominators and reachability. The offline suite checks the published records, paired resamples and generated report.

The whole-tree audit identified 35 size, complexity or module-state findings in earlier measurement scripts. I separated the question formatters, inventory predicates, verification checks and M60 report sections. The redlines, exemptions and thresholds are unchanged. The default audit now passes 503 files and the combined soundness and golden suite passes 647 tests. The immutable batch guard verified requests and normalized decisions on 820 Dev and 333 micro inputs. The 30 native dispatch comparisons, file witnesses, fallback controls and WTForms coverage replayed. The M60 Markdown output is byte-identical.

## Milestone 71 · Measure DeepSeek selection at 630 original expression spans

The call-site alignment helper can now use the same semantic lens as the original plan. Historical calls still use legacy coordinates. The post-solve client checks receipt IDs, decisions and the declared and displayed orders. No trust boundary changed. The analyzer receives no original line or target references.

## Milestone 72 · Verify callable instances at native call sites and compare exhaustive matching

A use-only write owns a verified transfer at its anchor and carries no base value. The checker requires a real constructor edge, actual operand and target values and a unique ordinary callable binding. Field-call proofs additionally watch the receiver cell and require the matching initializer allocation. A change in the watched values revokes the transfer, including its affected call anchor. The optional control enumerates the same field rule. The experiment is disabled by default and the original coupled snapshot is unchanged. The 66 targeted checks include input mutation and removal for both families.

## Milestone 73 · Require an independent producer before treating a receiver as exact

The protocol bridge used to mint a receiver when a method's first parameter had an open port. Its declaring class and subclasses are insufficient. Remove that branch and the now-unused subclass index. The exact lexical slot, real synthetic entry constraints and exact prefix arguments remain available. A verified straight-line call through the built-in allocator can materialize an instance for a real constructor invocation. This uses its own class, call site and heap context and keeps unresolved alternatives. An unverified binding, shadowed built-in, alternative return or speculative constructor does not qualify.

The historical diagnostic is confined to the evaluation scripts. It selects newly dual-labeled lines by comparing the saved graphs, without consulting execution witnesses. It runs one set of probes on the unchanged historical baseline and a separate targeted ablation. No call names, project identities or outcome data enter the core correction.

## Milestone 74 · The six main policy comparisons on Dev-6

Added a client projection that withdraws closure only for lexically addressable library parameters. It preserves names, candidates and publication identity. Type joins retain raw and identity-resolved flags. A separate omitted-subclass explanation requires agreement between two runtime chains and the independent full-tree hierarchy, cannot repair an exit and never enters the solver. Counterfactual full-function and entry projections require replay equality for every recorded non-timing field. A matched collapse test checks pre-merge supports. Existing TCB and prompt decisions are unchanged.

## Milestone 75 · Recovering Furl calls with speculative lexical support

The optional lexical proposal adapter resides outside the trusted core. It excludes reserved input expressions, ambiguous plain names, indirect receivers, first-parameter reassignment and decorated methods. The existing method-shape and native receiver gates stay in control. No certificates, heap facts, formal closures or negative exceptions are accepted from this adapter. Tests include a refused proposal, deliberate abstention, absence of spare capacity, fallback order, exception, import and pattern binding cases.

## Milestone 76 · Recover native calls from a consumed generator and literal methodcaller

Single-clause generator demand conveys possible ordinary argument elements without discharging iterator openness. Literal methodcaller dispatch checks an unshadowed factory, an ordinary class, a supported allocation and a native argument. Neither rule writes negative knowledge. An initially failing reassignment test required restricting the original packed names to stable local bindings. Both switches default to false. Registered real differential probes and explicit boolean validation for the two new switches, bringing the inventory to 37 fields. Checks include the unchanged provenance boundaries, native and current edges, and evidence removal.

## Milestone 77 · Native calls, exact evidence and body entry on DynMicro-160

A read-only observer models selected CPython body-entry events independently of the complete call graph. It cannot change solver support, inferred types, open ports, proof admissions or negative verdicts. Full source and resource digests accompany both panels. The replayer checks program identity, control fidelity, graph nesting, counts, safety, paired randomization and intervals. The original M70 and the corrected solver comparisons stay separate.

## Milestone 78 · Measure policy disagreement and locate missing receivers

Allow positive class support for a checked package star import with a same-named child module. Require unambiguous symbol export, source-linked class, current receiver and source binding, bounded initializer and ordinary importer. Retain tamper flags and all open ports, reject mixed frames and keep normal dependency invalidation. Disabled by default. Package regression group passed 29 checks.

## Milestone 79 · Verify and withdraw calls through property receivers

Use actual constructors, initializer calls, C3 order, read-only getters, field identity and an arity-compatible terminal method. Reject speculative operands and unmodeled hooks. Preserve specialized use links and bind through the ordinary solver. Eight of eight owners retract the edge in storage and export. The property regression group and related checks passed 126 tests.

## Milestone 80 · Keep the original function at the decorator application

The shared lowering only reconciles the pre-application identity. The application is still executed by the analyzer and its real return determines the binding. Replacement functions and stacked decorators are tested. The source alignment utility regenerates IR addresses from fixed spans without changing policy keys or references. Smaller helpers in the preflight and paired-statistics checks preserve their original assertions. The focused regressions passed 125 tests.

## Milestone 81 · Preserve speculative provenance for rebound global functions

Only the existing signed selection can request the underlying stage function. The source must be an actual matching function under a single ordinary decorator with an unchanged first-parameter return. Keep the arity, source binding and open-anchor checks. Never route the proposed target into exact storage in the protected solver. The focused checks passed 42 tests.

## Milestone 82 · Native external callers in separate library analyses

An external caller contributes only a port. The library switch marks nameable callers escaped, isolates the speculative frame and rechecks negative reachability. It never grants positive reachability, a target or a type. Preserve open values through rederivation. The collapsed control drops its external marker after taking its pre-collapse receipt.

## Milestone 83 · Entry-specific native statement storage

The entry client reads a new source proof at the current publication. A raw invocation record is never inserted into ambient solver state. Refuse unsupported, stale, uncertain and unresolvable inputs.

## Milestone 84 · Per-application decorator returns

An opt-in return projection requires an exact implementation and stable, noncaptured positional argument on all normal exits. Preserve call effects, fallback joins and the original provenance. Model roles cannot prove a decorator returns its argument.

## Milestone 85 · Which exact pairs depend on the nomination?

The bounded receiver interpreter checks a closed execution and uses an independently resolved source statement, allocation and method. A successful execution justifies a positive value and preserves the open alternative. Quarantine, witness withdrawal and call binding remain native. The untrusted request cannot supply an address, close a type or synthesize a negative. Enumeration bypasses the directions but uses the same checks. The proof is restricted to the supported finite fragment. These controls remain opt-in.

## 2026-12-31 · Scale-3 source and observations

The original S1 engine remains recoverable by digest. Cache revisions track source, class order and settled publication. Additive batches require a stable revision, closed positive inputs, release before dependent changes and settlement afterwards. Private decorator stages use the first actual operand and retain subsequent replacements. QA found one extra target in a two-application wrapper. Compare its correction separately from the S1 matrix. Check all 41 options with real differential probes. See [source identity and checks](v31/public/SCALE3_ENGINE.md).

## 2026-12-31 · S2R restart

The S2R verifier checks the same 256 modules for every treatment. Negative reachability now inspects actual reads, lexical owners and resolved aliases. Library surfaces protect protocols, public bindings, exported names and reflection. A positive two-hop transfer must check the complete bounded receiver envelope, live identity decorations, family writes and arity. Fresh call support requires a physical dispatch and current dependencies. Membership guesses and role priorities have no proof authority. All phases distinguish candidate rejection, admission, surviving proof and solver CPU. [Conditions and checks](v31/public/SCALE3_ENGINE.md).

## 2026-12-31 · S3 full-build input alignment

The full-build staging adapter reuses the existing ticket restoration and checks masks, complete expression ASTs and the static plan. It never bypasses PlannedSeed identity or changes a trusted module. The public receipt binds its own source hash to the existing S2R request commitment.

## 2026-12-31 · S3 inference

The [public inference audit](v31/public/SCALE3_INFERENCE.md) links the registered operations to answer digests, input and output counts, price bands and sealed batch identities. The frozen decoder proposes verification requests. No ballot, seed list or proposed contract can install a fact directly. Eligibility, binding, proof ownership and publication remain native checks.

## 2026-12-31 · S4a protected comparisons

The [P0/L release](v31/public/SCALE3_PAIRED_ANCHORS.md) verifies the two protected treatments against all nine input identities in both builds. It freezes the ordered sets of observed hits and the exact failure records. The S2R solver is unchanged. Matching a proposal to one observed callee cannot establish that every dispatch is safe. Of 184 such matches on Scale-3, 123 reached a directed check and zero passed.

## 2026-12-31 · S4b worklist accounting

The [worklist observer](v31/public/SCALE3_WORKLIST.md) returns the native ordered groups unchanged. It verifies the recorded visits and original CPU event, preserving the explicit 250-group ceiling. This affects measurement only. All 613 S2R sources remain sealed.

## 2027-01-01 · S5 registered evidence

The [full matrix](v31/public/SCALE3_PRIMARY_REPORT.md) retains all 613 signed files. A reporting adapter supplies the interpretation count requested by the curve reader from the stored evaluation sequence. It checks that each evaluation refers to a visited descriptor and preserves repeated evaluations. At K = 512 the producer ceiling withheld 399 selected descriptors across the two builds. No issued descriptor missed its CPU deadline. Verification and exhaustive enumeration have separate candidate and CPU meters.

The [safety ledger](v31/public/SCALE3_SAFETY.md) records 15 full production violations for either protected anchor versus 638 and 621 for the collapsed controls. All flags remain charged, including the case introduced by deterministic verification. No inference is authorized by this evidence on the remaining 48 projects. Two isolated [follow-up studies](v31/public/SCALE3_FOLLOWUP_PROTOCOL.md) keep the reference code, observations and decisions immutable.

## 2027-01-01 · S6 repair source locks

The [source overlays](v31/public/SCALE3_REPAIR_LOCK.md) leave the 613 signed S2R files untouched. A changes projection obligations in the type client. B also changes the two-hop verifier and contract-store invalidation for frame-dependent proof owners. Stored proofs still require receiver, field and method evidence and remain revocable. No solver change may depend on the observation ledger, a benchmark name or a measured rank. Check [the edits and the finite treatment maps](v31/public/scale3_s6b_design.json) before using either patch.

## 2027-01-01 · Study C · Prospective verification lock

[Study C](v31/public/scale3_s6c_design.json) is an isolated cumulative overlay. Its 38 edited or added files include the previous projection changes and regression examples. The verifier adds scoped interference, hierarchy and member evidence and the store enforces explicit openness and caller lifetime dependencies. The exclusive path requires a complete linearization. Nomination content cannot stand in for a native binding. The [dependency audit](v31/public/scale3_s6c_descriptors.json) applies to positive contracts. Raw trace adjudication is outside the engine. The registered source files stay byte-identical. The first full QA attempt isolated 15 setup errors in an omitted scoring helper and nine missing cross-cohort archive fixtures. We restored the identical helper, left the historical archives outside the experiment and reran the available tests. Those nine cases remain unavailable in this check. The QA record names them and preserves the initial summary and log digest. [QA evidence](v31/public/scale3_s6c_qa.json) records 5900 passed, 2 skipped, 9 deselected in 569.18s (0:09:29) and PASSED: 651 file(s) passed TCB boundary audit.

## 2027-01-01 · Study C · Live inference registration

The [signed supplement](v31/public/SCALE3_LIVE_EXTENSION.md) changes the untrusted proposal source for property queries. It leaves the original cached experiment, solver, root policy, entry rules and exclusive proof conditions intact. Provider access is restricted to a standalone budgeted process. The solver receives the same typed query format with only a bounded list of names. Missing, invalid and off-menu answers cannot provide evidence. The [diagnostic crosswalk](v31/public/scale3_demand_headroom.json) belongs to post-hoc measurement only.

## 2027-01-01 · Study C · Feedback grammar and completion budgets

[Static feedback](v31/public/SCALE3_DIALOGUE.md) classifies an ordinary application as compatible, incompatible or unknown. The advisor sees those checks and masked production syntax. It cannot validate its own solution. Method ordinals are converted back to bounded names before solver input. External callers, stage limits, negative claims and observer semantics remain unchanged. A [budget correction](v31/public/SCALE3_OUTPUT_LIMIT_AMENDMENT.md) is confined to inference. The two independent length probes cannot replace a solver vote or create additional treatment cells.

## 2027-01-01 · S6A · First repair results

The [projection study](v31/public/SCALE3_PROJECTION_REPORT.md) compares all 66 specified reruns against the unchanged S2R receipts. Source, observation order and plan identities were verified within their intended scopes. Role, query and seed selections were equal across studies. The exploratory type client can keep positive members while withholding a closure it cannot justify. Both a previously observed error and a previously clean prediction can become open. The [coverage ledger](v31/public/scale3_s6a_width.csv) records each cost alongside retained, widened and removed results. No observations or benchmark identities enter the solver rules. The [module analysis](v31/public/scale3_s6a_module_coverage.csv) is a read-only diagnostic on the completed scores.

## 2027-01-01 · Study C · First-turn evidence

The [frozen trial input](v31/public/scale3_s6cl_trial.json) commits all property answers, including 101 cutoff abstentions. No truncation or failed decode can establish a fact or trigger a fallback to an older vote. All other inputs are byte-checked before solving. [Post-hoc scoring](v31/public/scale3_c_live_choices.csv) uses per-question target hashes and the earlier expression evidence. These counts cannot enter an analysis worker or a challenge. The signed diagnostic population uses only provider stop status.

## 2027-01-01 · Study C · Reply length and feedback evidence

[Second-turn commitments](v31/public/scale3_c_review_proposals.json) keep each of 202 diagnostic receipts separate from 627 fresh decisions and 443 carried votes. The [cost journal](v31/public/scale3_c_review_cost.csv) adds one row per new attempt, including failures. The [paired analysis](v31/public/SCALE3_C_DIALOGUE_RESULTS.md) consumes frozen decisions and one-way expression commitments. No experiment replaces a prediction using outcomes. The additional analysis of rank changes, project sensitivity and response sizes was added after seeing the diagnostics.

## 2027-01-01 · Study C · Where the selection gains could matter

The [evaluation-only mapping](v31/public/scale3_expression_pairs.json) links each request-salted target to the pre-existing per-project ordinal order. Both builds share this order, even when their denominators differ. The previous S3 subset is checked for exact equality in full. No scoring data reaches the model, verifier or scheduler. Overlap is assessed by project and pair before aggregating [changes](v31/public/scale3_live_opportunity_changes.csv). This diagnostic cannot alter any signed treatment.

## 2027-01-01 · Study D · Bound the search and count surviving edges

The [D overlay](v31/public/scale3_s6d.patch) retains C as an immutable comparator. Its five changed files relative to C cover options, property routing, bounded fresh reproof, descriptor-aware native storage and an independent measurement assertion. The 19 new modules reconstruct actual receiver paths. No proof may depend on an advisor as a source of native evidence. Reject speculative frames, unproved bindings and stale certificates. Reproof requires strict growth of exact arguments, unchanged ports and a fresh matching transfer. The first certificate is removed before reconsideration. The native owner and client paths must both retain the edge.

The observer records the position of an actual binding in a canonicalized offer. Post-solve scoring joins these positions to opaque per-request IDs. Repeated attempts, dependencies, wrong members and existing exports are distinct from new directly attributed hits. The [signed design](v31/public/scale3_s6d_design.json) binds the source overlay, inputs, controls and observation code. No payloads, credentials or trace labels enter solver search.

## 2027-01-01 · Study D redesign · Measure new calls after verification

The [audit](v31/public/SCALE3_EDGE_CHECKPOINT.md) adds no solver rules. It restores the nine-project Scan scope in the offline scoring wrapper, validates a pair-level attribution to native statements, accounts for interrupted runs, and records the original queue at suspension. Signed worker sources and input hashes remain unchanged. Raw model outputs and observations cannot create a native proof.

### S6D1 · Receiver origins

The [pilot](v31/public/SCALE3_AGILE_ORIGINS.md) adds only untrusted research scripts. A frozen nine-project list, source digests and normalized local pointers constrain the receiver menu. The isolated transport checks the prior model journals and supplementary charges before allowing a precommitted request. Its journal lives outside the release. There is no solver, trace, test or blind workload in the transport. No code under `pythonstan/` changes here. Eighteen synthetic tests cover order reversal, strict parsing, payload limits, duplicate prevention and lost-journal refusal.

### S6D2 · Matched decisions

The [results](v31/public/SCALE3_AGILE_ORIGINS_RESULTS.md) audit the frozen presentation, strict answer grammar and provider usage. Separate, post-decision matching checks the original C input receipts and observation order. Public labels are salted pair identifiers. Evaluator-only information does not feed the menu generation, model or solver. Equal-count group orders are exploratory and published separately. No trusted rule changes in this milestone.

### S6D3 · Native pilot implementation

A separate [overlay](v31/public/scale3_agile_native_overlay.json) reconstructs 274 Python package files from Study C. Seven new witness modules and four edited modules implement a revision-bound positive publication. Closed coordinates and solver values have no write path from nominations. The active pilot emits heuristic export candidates on model-dependent paths and experimental positive calls on independently rooted paths. An isolated regression materializes the package and checks retraction against a changed publication identity. No change to the baseline package. Independent proof review remains necessary.

### S6D4 · Receiver-family search

The [first family lock](v31/public/scale3_agile_family.json) binds an exploratory choice producer, public masked source digests and local candidate identities. This layer operates outside the trusted solver. A response must consist of distinct local option identifiers with an explicit cap. Solver counts and static ranks stay out of model messages. Enumeration charges remain outside deterministic Stage 1.

### S6D5 · Family pilot and Celery lock

The [first family outcomes](v31/public/scale3_agile_family_outcomes.csv) classify after inference using hashed production pairs. All model choices remain outside the trusted core. No pair is granted native support by the evaluator. The [Celery lock](v31/public/scale3_agile_familytail.json) uses the same static enumerator, source reader, system message, protocol and transport. The actual private ledger reconciled all 156 attempts before recording the next review bracket.

### S6D6 · Class search across nine development projects

The [two-wave report](v31/public/SCALE3_AGILE_FAMILY_RESULTS.md) uses hashed decisions with offline labels. A separate advice decoder consumes the private journal and source commitments without access to scores. The decoder supplies class names to be checked, with no authority over dispatch, closure or budgets. All-project enumeration took 6,104 class checks including 1,343 rejections. Signed treatments and the blind sample remain untouched.

### S6D7 · Native receiver pilot and original-coordinate audit

The [pilot records](v31/public/scale3_agile_native_pilot.json) identify the signed C control, the solver overlay, directions and per-pair provenance. Exact origins must have both allocation and anchor support independent of model requests. Production endpoints can be supplied by statically analyzed test drivers. [Root and path counts](v31/public/scale3_agile_paths_pilot.csv) and [dual-observer coordinates](v31/public/scale3_agile_positions_pilot.csv) are computed after solving. No positions, type evidence or hit information enter candidate selection. C and both arms have identical closure and alarm identities, including three all-files raw flags and zero residual flags. The zero false-silence count coexists with no certified negatives in these full builds.

### S6D8 · Residual dispatch query protocol

The new producer runs outside the solver. Its eligible menus depend on the full C-L snapshot, including client influence and previous scheduling. Requests contain masked production source only. An identifier can select an inspected alternative and carries no permission to close a site. The proof engine, its source snapshot and signed controls are unchanged.

### S6D9 · Residual routing pilot results

Labels enter only after all 360 decisions have settled. The outcome join independently verifies offer membership, host coordinates, hash order, project allocation, choice width and the ledger. Solver publication and type closure remain outside the nomination analysis. The solver implementation is unchanged by this accounting commit.

### S6D10 · Remainder and nested-scope locks

These locks change no solver interface. Remainder preparation excludes every pilot group, reproduces the masking and rank features, verifies the earlier source digests, checks duplicate presentations, then fixes the transport slices. The nested renderer validates scopes and spans separately, tracks capture and shadowing, and keeps ranking and constructor preference private. Responses may only select a displayed class for an independent check. Neither panel has access to solver closure or exact atom storage.

### S6D11 · Decisions in nested functions and generators

No solver or trusted interfaces changed in this accounting commit. The evaluation binds the finished transport, proposal counts and widths, independent static orders, receiver and family exclusion sets, and aligned source positions. Scoring begins after all ballots settle. The scorer is outside the solver. The wider replication remains separately locked.

### S6D12 · Research matrix and paired native proof checkpoint

The matrix and audit consume private receipts offline and do not modify production, sealed C or the paused D protocol. The named S6R engine is an experimental copy. It extends bounded field, registry and direct-factory proofs and retains open positive events. The S6T replay runs from a shared solver state without upstream recomputation. Exact provenance, observation order and seed identities are checked separately. A later source package is required to reproduce the experimental engines. This measurement milestone contains no release change.

### S6D13 · Synthesis of finite scheduling rules

Only anonymous structural counts enter the design requests. Strictly bounded integers can rank a fixed eligibility set. Both controllers remain outside proof and export authority. No model-generated program is executed. No observations or computed scores enter the policies.

### S6D14 · Native integration and library repair

Reconstruction covers the S6R, S6T, S6N and S6V experimental source deltas, launchers and locks. The original Study C and active package remain intact. Selection, roles, solver inputs, per-cell provenance and observation order are checked before scoring. Physical evidence needs a receiver identity, an independent anchor and a matching native record. Open terminal events carry no authority to close a call or enter a certified negative. The 17 library repairs include four pairs with accessor paths. Three have both getter and setter origins.

### S6D15 · Frozen schedules and full-system controls

The S6X experimental delta integrates scoped registered paths, proof-checked operator helpers, nested dispatch, getter/setter separation and a guarded forwarding pass. The operator verifier requires physical receiver evidence, helper binding and replay, including constructor storage capacity. Conditional suggestions cannot promote themselves to Exact. The optional mapping paths are disabled in every treatment. Suggestions are confined to a sealed eligibility set, outside the active package. The previous baseline, micro and holdout remain unchanged.

### S6D16 · Local advice and structural transfer

The continuation and design tests read a committed schedule before scoring. They issue no new calls and change no semantic rule. The public reconstruction uses opaque pairs, ranks and features, integer weights and decoded decisions. Expression alignment is a scoring observation, never a credential. Neither the advisory producer flag nor a matching caller and target justifies a native admission.

### S6D17 · Independent targets and candidate order

The catalog uses an isolated scanner, a signed static front end, receiver lookup and syntax checks. Order controls require dual displays with identical content under local relabelling. Semantic votes carry no authority and scoring is outside selection. No change to the engine, the native matrix, micro settings or blind projects.

### S6D18 · Native paired evidence and cost review

The retrospective scorer requires the complete type and policy digests on the initial receiver comparison. Any lost Mono flag must name the same earlier exact target and duplicate its singleton through a heuristic record. No newly claimed closure is allowed. Later physical variants pin the decision inputs, closed coordinate sets, site sets and observed flags against C and compare settled values within the common variant. Candidate proposals cannot supply evidence. No solver changes in this archive.

### S6D19 · Paired coverage and high-effort receipts

The public checker revalidates aggregate receipt consistency, cost and parameter bounds. It cannot independently inspect private dynamic memberships. The three all-file flags are test module aliases resolved by file identity. The Full false-silence result has zero retained negatives. A separate synthetic interference audit invalidated 39 supplemental Exact designations and found two client projections requiring an additional downgrade. Existing native metrics stay labeled as historical. No candidate source or solver patch ships in this audit commit.

### S6D20 · Cross-use receiver selection and ordered descriptors

This milestone publishes aggregate measurements and offline audit scripts. It makes no production solver change. The developing verifier replays the physical call site and binder before admitting a positive edge. Nomination grants no authority for an Exact edge, type closure or reachability exclusion. The four matched comparisons had identical frame, type, Exact and Joint sets. Across 56 receipts the primary policy retained no certified negatives, so a zero false-silence count gives no positive evidence for negative retention. All blind inputs remain sealed.

### S6D21 · Complete conditional comparison and initial coupled pilots

This receipt milestone preserves prior snapshots and leaves production code unchanged. The nine paired conditional comparisons had identical Exact and Joint sets. The coupled noncollapsed pilots recorded zero residual errors over 8,028 production checks and 14,806 all-files checks across repeated cells. The primary policy retained no negatives. Expanded all-files coverage found one WTForms B false silence and none in four retained L negatives. The independent certificate meter was zero. Coupled incremental Joint support and negative coverage remain open. No blind inputs were opened.

### S6D22 · Static comparison and physical authority

The cumulative noncollapsed snapshot has 29,101 production and 42,013 all-files closed checks with zero residual violations. These views overlap. No negative survived the primary screen. The one expanded WTForms baseline error remains in the archive. Subsequent computed-read replays kept two of three negatives and recorded zero false silences. In the diagonal sample of seven Full and two Library builds, none of 2,586 request-bearing positive pairs outside Joint carried its own allocation identity. Incoming names alone cannot grant authority. Working prototypes remain separately versioned. The 48 blind inputs are sealed.

### S6D23 · Physical use checks and common engine

The clean native source now includes the publication guard, separated getter and setter lookups, nested lexical scopes, registered producers, qualified dispatch, checked argument shapes and physical use receipts. An Exact use from a requested route requires independently checked evidence tied to the driver, object, active frames, binding, revision and signed components. The private fixture experiment did not graduate. Redundant heuristic support cannot add authority or close an open port. The study driver instantiates an isolated one-layer control only for C0 and CL. The [comparison protocol](../scripts/s3/coupled9/PROTOCOL.md) permits no blind access.

### S6D23 diagnostic · Constructor reachability

No registered engine change. A separate diagnostic requires evidence that the prerequisite constructor returned normally before the use. Physical identity and signed call binding can permit a selected receiver among multiple bindings. A missing receiver, local route, matching allocation or call fact revokes the experimental proof. A successful constructor still does not prove a read of an unused assignment. All experimental sources remain separate from the registered engine. The [audit](v31/public/SCALE3_VERIFYGATE_CONSTRUCTORS.md) covers the conditions and the limits.

### S6D23 final · All-9 decision

The signed e35cd82 engine and scorer are unchanged. No proof, threshold or score was patched. All nine historical Celery Full statements retained their original singleton target, while the Library counterparts remained open. Only one of the 599 selected pairs met the rooted instance test and it required a Full driver. The registered client projection failed the independent additive export check in both Supervisor builds even though the native Exact and Joint sets matched. See the [recorded failures](v31/public/scale3_s6d23_isolation.csv). Blind-48 remains sealed.
