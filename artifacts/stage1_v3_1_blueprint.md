# Admission conditions and soundness scope

## Domain

Let a state carry exact-origin support E, heuristic support H and open ports O. A closed value requires O empty and H contained in E. An empty closed support alone is never proof that a call is impossible. An exact-origin abstract atom can be an overapproximation. It is neither a concrete witness nor evidence of uniqueness.

## Choosing policies without laundering values

Let p range over a bounded, statically validated family. For every p require a monotone transfer Fp and a simulation condition for the full input footprint, including store, implicit dispatch, calls and exceptional effects. For each concrete transition from a state represented by x its successor belongs to the concretization of Fp(x). A selector merely chooses p. Universal quantification over p makes the inclusion valid even if the choice was adversarial. A changing policy need not induce a monotone function of x. Freeze the selection per epoch or join old and new results and re-establish a post-fixpoint before publication. A rejected choice uses an admitted fallback.

Exact provenance follows only for consequences justified by that transfer under its recorded dependencies. If all these dependencies are closed exact and the transfer introduces no opaque effects, its derived support is eligible for E. A model-proposed value is absent from this derivation. Any unmodeled effect retains a port. A widened value can be sound for inclusion without justifying exact negative information.

## Two provenance contexts

Split entries by a predicate on the full input footprint, closed-pure versus otherwise. Join only like entries. A concrete call represented by an entry remains represented by that entry's bucket because join is extensive. Apply the sound transfer in each bucket and dispatch results back only through matching call contexts. A tainted write to a shared region invalidates dependent closed summaries. A split of just formal arguments is insufficient. At most two buckets exist per original context and function, a bound on labels rather than wall time. An unresolvable caller must consume the join. A fresh epoch must recompute any proof invalidated by an alias or source change.

## Joint inductive checks

Let C be the finite set of candidate clauses in a fixed verified fragment. Retain an element of S only if the concrete entry implies it and each abstract normal back-edge under the conjunction of S implies it. Initiation uses the entry independently of S. The operator intersects this result with S. Removing assumptions only enlarges successor overapproximations, so the retention operator is monotone in the set of assumptions provided the transformer is monotone and the same footprint is used. Descending iteration from C stabilizes after at most |C| strict deletions, plus a final check. By induction it contains every other post-fixed subset. Every retained clause holds initially and after every step assuming the conjunction. An unreachable or unsupported entry cannot generate a certificate. Unknown calls, mutation through aliases outside the region and unaccounted exception continuations invalidate a frame claim.

For an unconditional normal-return summary require an explicit terminating return on each checked normal path. An exceptional exit has no result and cannot give a normal return fact. Reject finally, external effects and dynamic fallthrough outside the proved syntax. For key dispatch a precise lookup additionally requires statically identified object identity, actual key and complete modeled writes along that entry path. A changed key, write or import invalidates the derivation.

## Open discovery and the closed shield

A resolver indexes the same masked snapshot as the solver. A proposed symbol must be in this index. Direct-call arity and keyword checks operate on the correct bound or unbound signature. A receiver when available must match the proposed owner or its verified method resolution chain. Ambiguous star expansion, unknown descriptors or a missing witness cannot justify a precise target. Even when all checks pass, a feasible name is not proof that the call occurs. Only heuristic support plus a preserved or fresh port is admitted unless an independent derivation certifies the dispatch. If a site already has a nonempty closed certificate, open seeding must abstain. Neither untrusted names nor model omissions may remove an existing edge.

## Negative reachability

Withdraw a negative verdict when an implicit protocol, unmodeled reflective call, escaped function or reachable unknown remains a possible predecessor. A withdrawal changes only a negative result to unknown. It is not an observed edge. Reachability results can therefore lose selectivity. Track the count of withdrawn negatives, the evaluated universe, checked executed endpoints and residual false silences together. Missing type or trace data is reported as unavailable.

## Replay and experiment boundary

Run discovery and evaluation separately on content-addressed inputs. The interpreter never imports target code or reads ground-truth files. Gold edges and sidecars are joined only after prediction. Native output and the optional specialized client view are separate artifacts. The arguments above are obligations for a checked subset, not proofs for unrestricted Python or for the entire native analyzer.

## Finite entry specialization

The theorem is conditional on a fresh, stable source snapshot, an ordinary self-contained flat module loader, standard intrinsics, no external mutation or asynchronous effects, and a specified call to a zero-argument function. No claims are made about concurrent imports, arbitrary heap inputs or other invocations.

The abstraction represents a single literal per value and a distinct identity per supported constructor or container allocation. Each scope contains a local environment and one module reference. A shared reference maps to the same abstract allocation, including through tuples, dictionary entries, method binding and positional partial application. Induct on the sequence of supported syntax transfers. Pure operations are restricted to checked primitive operands. A load uses the last strong write at the same identity and key. The permitted class model has a fixed single-inheritance chain and explicit method-binding cases. Object hooks, unsupported descriptors, external code and ambiguous effects force refusal. Each function activation checks arity, records the caller and creates a fresh frame. A loop guard is interpreted at every step in the current full heap. A return propagates the actual supported result to the matching continuation.

Every recursive transfer or loop step consumes fuel. Exhaustion, unsupported operations and unmodeled exceptions discard the whole candidate. Hence a successful finite derivation establishes the set of supported function calls for this initial invocation. It does not establish that a branch is dead for other callers. Projection applies only to in-project function pairs from visited scopes and preserves other pairs. The negative claim is limited to functions defined by the loaded modules and absent from this complete invocation. Budget exhaustion cannot turn partial evidence into a proof.
