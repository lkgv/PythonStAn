# Scale-3 runtime evidence protocol

31 December 2026 UTC · Development projects 6, 39 and 40 only

## Why one capture pair is excluded

The first Celery monitor and profile runs each collected 2,642 test cases, reported 2,611 passes and 10 failures, and agreed on 2,607 passing test IDs. Six failures were common. The number of passing tests with at least one captured project type was 2,609 in the monitor run and only 1,026 in the profile run. The corresponding counts for project call links were 2,576 and 1,008. In the profile run the stack for a prefork timeout ended inside the Python profiling callback. Python can unset a profiling hook when the hook raises. The earlier probe did not check for this condition, so the exact point of loss cannot be established from it. See the [rejected pair](scale3_interrupted_capture.json).

We excluded that entire pair before any inference, including the 4,322 all-files pairs that would have survived the event intersection. The replacement runs keep the test sources and target fixed. At setup and on entry and exit from the call phase the probe tests the active profiling callback or monitoring event mask. It records interruptions, restores a missing profile only into an empty slot and excludes calls with lost coverage. A hook owned by another tool is left alone. A change that begins and ends between checks can still go undetected. The per-test timeout for both Celery runs is 600 seconds, up from 100 seconds. A timeout is a failure. We do not synthesize any test results.

## Evidence populations

* Supervisor runs `supervisor/tests`, Lektor runs `tests` and Celery runs `t/unit`. Celery integration and smoke suites outside that target have no fresh coverage. Neither a missing project edge nor a failed test establishes that an edge is impossible.
* We collect on the test thread and original process during the call phase. Tests run inside a fresh, disconnected Linux namespace with synthetic user and group records and a loopback hosts file. All test sources are disposable copies. Collection, setup, teardown, background threads and child processes do not contribute call-phase evidence. The denominator excludes failed, skipped and incomplete cases. Subtest passes never create independent test IDs. A nonpassing subtest disqualifies its parent.
* Each project has two independent executions on CPython 3.12. Retain an event only if both observers recorded that event under the same passing test ID. A matching callee in an unrelated test is insufficient. Collapse to pairs after the join. Keep the exact caller span for expressions where a unique original call maps to the same AST node in the masked tree. Report ambiguous or non-call positions separately. Type records include action, owner, variable and identity information. Class observations, metaclass observations and file-backed owner identity remain distinguishable.
* DynaPyt counts describe the pinned historical denominator without reconstructed edge identities. The separate archive reference uses the digest of the uncompressed ledger, verifies the Git LFS pointer and matches every referenced snapshot Python file to the pinned project. Historical and new populations are scored separately.

## Reproduction

An offline replay of the published receipts needs no provider access. From the branch root, run `bash scripts/replay_v3_1.sh`. Reacquiring the raw observations requires the pinned public repositories, dependency distributions, CPython 3.12, Linux user namespaces, Bubblewrap, Git and patch. Use a new private directory outside the repository. The following commands use the active Python installation. The stage and install steps need public network access. They do not contact a model.

```bash
S=$(mktemp -d)
bash scripts/v31/s3_observers.sh "$S" stage
bash scripts/v31/s3_observers.sh "$S" install
bash scripts/v31/s3_observers.sh "$S" copy
bash scripts/v31/s3_observers.sh "$S" audit
bash scripts/v31/s3_observers.sh "$S" observe
```

The copy step reconstructs the earlier probe revisions for Supervisor and Lektor and the excluded Celery run from two patches. The observe step uses the guarded version for Celery. The [environment manifest](scale3_observers.json) lists distribution versions, metadata digests, Python source counts and aggregate digests, plus the actual probe hashes. The Lektor version and entry-point metadata are assembled locally from the pinned source. No project package is installed over the test copy. A packaging or wheel change can cause the dependency audit to fail. The host binaries, system libraries and scheduler remain environmental dependencies. Timeouts and external-tool availability can change results.

For each successful pair the raw data stay under the supplied staging root. The assembly command does not copy any live inference credentials, caches, test source, raw transcripts or request bodies into the public evidence.
