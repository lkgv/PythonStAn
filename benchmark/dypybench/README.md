# DyPyBench deployment cohort

The 50-project registry at `/mnt/data_big/DyPyBench-main/text/github-url.txt` contains 44 projects marked `PASS` by `01-memory/FINAL_REPORT.md` in `dypybench-deploy-records-20261130.tar.gz`. The inventory records each deployment project ID, the local registry row, its original Git remote, its exact checked-out commit, and the available call-graph trace. The deployment IDs and registry rows describe different registries. The inventory matches them by Git origin.

Read-only `docker cp` against the stopped `dypybench` container verified each origin and commit from `/Project/project<ID>/.git/config` and `HEAD`, resolving symbolic branch refs where needed. Use `/Project/project<ID>` as the source checkout. The container holds instrumented copies under `/DyPyBench/temp/project<ID>`. No external project tests were executed to verify this inventory.

The archived `PASS` directory supplies 41 call graphs. All 41 matched the corresponding container artifacts byte-for-byte. For click (project 10), the `PASS` artifact is the verified graph and the separate `WEAK` artifact is an earlier run. Seaborn (26), MoviePy (42), and structlog (50) passed and have nonempty, verified container graph files. Their JSON graphs are absent from the archive. The archive has call graphs and does not provide normalized runtime type observations.

The final deployment report marks Paramiko (54) as `PASS` in the expanded 58-project deployment. Its source checkout in the same container is `/Project/project54` at `d60d5c17d78f344b51ed651e796d2931133a9b22`, with origin `https://github.com/paramiko/paramiko.git`. Its graph is `/DyPyBench/temp/project54/dynapyt.json`, SHA-256 `eb1ccad2f8ae7d470a1d02c535d6fc776ac893b62c96eb46ef2629c1989e42f9`, with 10 caller entries and 37 recorded callee entries. The graph is absent from the archive. The selected 50-project registry does not contain Paramiko.

The trace files are adjacency maps. Caller names can contain `.DyPyBench.temp.project<ID>.` prefixes, and callee strings can carry `###.orig`-file and line suffixes. The project 39 graph also contains a caller for project 38. Normalize the target project's caller prefix and preserve the evidence scope when evaluating edges. Caller counts and recorded callee counts describe the raw files, prior to normalization, filtering, or deduplication.

## Materialized static inputs

The staged dataset is under `/mnt/data_big/DyPyBench-main/pythonstan_v2_inputs`. Its `manifest.json` provides each project's source path, checksum list, and exact DynaPyt JSON path relative to that directory. The source snapshots retain the Git-tracked Python `.py` and `.pyi` files and tracked `.cfg`, `.ini`, `.toml`, `.json`, `.yml`, and `.yaml` files up to 1 MiB. Paths retain their checkout-relative source and test layout. Git metadata, virtual environments, generated caches, symbolic links, and non-source assets are outside the snapshots. These are inputs for static analysis and are incomplete as test deployments. The snapshots and truth files are read-only.

Source paths and Git blob identifiers come from each deployed checkout's Git index. The per-project `working_tree_overlays` lists retained files whose bytes differ from that index. The checksums record the exact materialized working-tree bytes. The deployment's original graph is preserved byte-for-byte from the archive where supplied, and from the stopped container for projects 26, 42, and 50. No code from the projects was run or installed during materialization.

## Reproduce the offline cohort

Run from the checkout with the [reconstruction environment](../../README.md) and GNU `timeout` and Linux `prlimit` available. Choose a fresh output directory. The launcher records all case statuses and worker return codes and exits with status 1 if any trusted preset reports a closed miss.

```sh
conda activate pythonstan-reconstruction
python benchmark/dypybench/run_isolated_cohort.py \
  /mnt/data_big/DyPyBench-main/pythonstan_v2_inputs /tmp/pythonstan-cohort-run \
  --workers 8 --wall-limit-seconds 240 --address-space-gib 2 \
  --max-refinement-queries 12
```

Use repeatable `--project-id` and `--preset` options to limit a diagnostic run. The presets use the repository's deterministic LLM fixtures and a 50,000-token ledger per case. [Trace normalization](trace_normalization.md) · [Run results](results/README.md)
