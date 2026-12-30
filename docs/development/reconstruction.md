# PythonStAn v2 reconstruction

The reconstruction branch follows the 40 cards and 12 waves in the
[task manifest](../../05_Task_DAG_and_Review_Audit_Manifest.json). The v1
snapshot comes from `dev-cocktail-analysis` at
`88350db479e4d1a8db8baecb244a138a08685dab`. Its mandatory baseline suite
passed 36 tests before the move to `legacy_archive/`.

## Environment and gates

Development and acceptance use the Anaconda environment
`pythonstan-reconstruction` with Python 3.12.16. The installed gate versions
are Ruff 0.17.6, mypy 2.4.1, pytest 9.2.0, and coverage.py 7.18.0.
Install the package and development extras using the [setup instructions](../../README.md).

Each card was checked in its own Git worktree. Its acceptance commands check
write paths, import and execution boundaries, formatting, strict typing, and
per-module line and branch coverage. All 40 card commits are reachable from
the integration branch. The final integration suite passed 450 tests. Tier 1
passed all three tests, and both TASK-40 modules passed with 100% line and
branch coverage. The local checks ran in Conda. The matching GitHub Actions
workflow is included for subsequent runs.

The charter's coverage regex needed a TOML literal string. The verifier checks
line and branch coverage independently, inspects both paths of a Git rename,
and fails when its tools are missing. The AST linter permits subprocess imports
in the task verifier and the dynamic truth tracer. The verifier uses its
subprocesses for the development gates and the tracer uses its subprocess to
observe runtime behavior in the evaluation environment.

The archive and manifest setup use a separate bootstrap commit because those
paths fall outside the TASK-01 write list. The audited manifest has 117
distinct allowed write paths. The adaptive bitset uses a canonical inline
singleton for every valid index, including indices above the inline block
width, so that adding and removing other bits preserves canonical equality.

## Dataset and frontend checks

The [DyPyBench input inventory](../../benchmark/dypybench/README.md) selects
44 PASS entries in the local 50-project registry and pins their exact source
and graph hashes. The static frontend smoke scan discovered 4,180 Python files
in the staged inputs. It isolated two syntax errors. Another 4,178 files
completed three-address lowering.

The initial IR and CFG scan compiled 1,688 files. After adding assertion and
unpacking support, the scan compiled 2,458 files, returned a typed unsupported
syntax result for 1,720 files, and isolated the same two syntax errors. The
scan recorded zero unexpected exceptions. After adding deletion and simple
iterator lowering, the scan compiled 3,112 files, returned typed fallbacks for
1,066, and isolated the same two syntax errors. Augmented assignment, break
and continue, try/finally, and wildcard imports account for most remaining
unsupported syntax. These figures measure frontend phase completion.
The plan's 256-line `benchmark/generators.py` performance probe stops at
the augmented assignment on line 12. Its timing target remains unverified
for a complete analysis.

See the [cohort evaluation report](../../benchmark/dypybench/results/README.md)
for observed call-graph recall, closure audits, and the empirical scope.

## Analysis boundaries

The local interpreter joins abstract states at CFG blocks. The orchestrator
consults the partition advisor and retains conservative open boundaries where
the current local path lacks evidence, including ordinary interprocedural
effects. The global solver also retains open boundaries for unmodeled C3
and descriptor resolution, variadics, and some default-argument bindings.
Branch feasibility runs through the SMT gate. Invoking its multi-hop check
requires certified interprocedural paths, which the orchestrator currently
does not supply. Loop synthesis records an abstention when trusted replay
evidence is unavailable.
