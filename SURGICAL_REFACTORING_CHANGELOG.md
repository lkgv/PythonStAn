# PythonStAn Wave 1–4 Surgical Refactoring Changelog

Base Snapshot: `commit ae80f7a6b2767003eea1d6b83a33df10f3c5965d` (`01_PythonStAn_Clean_Source.tar.gz`)
Verification: `344 / 344` Golden Probes PASSED (`0` regressions), `86 / 86` modules byte-compiled cleanly.

## Summary of Modified Modules Across Waves 1–4

### Wave 1 — Frontend & Global Andersen Pre-Analysis (Ultra-Low FP Foundation)
- `pythonstan/frontend/symbol_index.py`: Auto-aliases single-package `src/` layouts (`src.<pkg> -> <pkg>`) during re-export finalization so package imports resolve without file drops.
- `pythonstan/frontend/entry_discovery.py`: Recognizes `django.test.TestCase` / `SimpleTestCase` / `TransactionTestCase`, safe test decorators (`@override_settings`, `@modify_settings`, `@skip*`), and mixin-based unittest test classes (`class DiskCacheTests(BaseCacheTests, TestCase)`).
- `pythonstan/frontend/clue_extractor.py` & `pythonstan/untrusted_llm/clue_sanitizer.py`: Extracts `os.environ.setdefault(...)` and module-level uppercase config dicts (`CACHES = {'default': {'BACKEND': 'diskcache.DjangoCache'}}`), while filtering build/coverage/HTML noise.
- `pythonstan/tcb_core/global_base/constraint_builder.py`: Wires `@pytest.fixture` (`return` and `yield` `SlotKind.RET` channels, including class-scoped and `name=...` fixtures) to `test_*` parameters, plus stdlib `Thread`/`Process`/`Timer(target=fn, args=(...), kwargs=...)` callback invocations.
- `pythonstan/tcb_core/global_base/incremental_solver.py`, `solver_constructors_oop.py`, `oop_mro_processor.py`:
  - Module-scoped constructor cleanliness guard (`_module_constructor_clean`) so `setattr` in unrelated test files does not abort `@property` / decorated-method class instantiation (`Cache`, `Deque`, `Index`, `FanoutCache`, `click.Command`), while strictly preserving shadowed-`property` and `exec`-tampered openness.
  - Open-namespace external base class stubs (`$ext_base:<cls>:<pos>`) for classes inheriting external stdlib/framework ABCs (`Deque(Sequence)`, `Index(MutableMapping)`), enabling partial-MRO dispatch while preserving `omega_open` soundness.
  - PEP 3135 Python 3 zero-argument `super()` resolution (`_zero_arg_super_proxy`) and `AtomKind.SUPER_PROXY` MRO attribute lookup (`_attribute`).
  - Non-data descriptor instance attribute binding (`_is_data` / `_bind_member`) for composite attributes (`self._cache`, `self._shards`).
- `pythonstan/clients_and_eval/call_protocols_proj.py`: Suppresses spurious `__getattr__` fallback edges when `stmt.attr_name` statically resolves along the receiver's MRO.

### Wave 2 — Stratified Demand-Driven Refinement & Local Abstract Interpretation
- `pythonstan/tcb_core/global_base/fast_path.py`: Stratified query budget (`40%` polymorphic `CALL_CALLEE`, `35%` reflective `CALL_CALLEE`, remaining `VALUE`, with per-module cap `max(10, limit // 4)`) emitted in transactional `Producer (VALUE) -> Consumer (CALL_CALLEE)` order so `VALUE` queries never starve call-target refinement.

### Wave 3 — Finite-Set Demand-Driven QF_UFIDL SMT Pruning
- `pythonstan/tcb_core/smt_seal/multi_hop_encoder.py` & `qf_ufidl_z3.py`: Replaces global project-wide `1,285`-class universe enumeration with slice-local finite candidate domain `D(v)` + single open sentinel `c_omega` (`157,937 B -> 550 B` mean SMT-LIB2 size, `2,107.40 ms -> 0.92 ms/query` on `libz3.so.4`, `0%` timeout, `100%` Native/Z3 equivalence).

### Wave 4 — Constrained Lightweight-LLM Neuro-Symbolic Agents & TCB Gates
- `pythonstan/untrusted_llm/open_seed.py` & `pythonstan/tcb_core/orchestrator.py`:
  - `SessionSymbolSearchIndex` multi-signal retrieval scoring (config/type clue match + structural `req_methods` MRO coverage + PEP 570 arity check + subtoken IDF) producing compact Top-20 `candidate_menu` prompts (`~600–1,050` tokens/req vs `100,013` tokens previously).
  - `_TRUE_STDLIB_ROOTS` 0-token abstention (distinguishing Python stdlib from framework DI proxies like `django.core.cache`), root-origin + DI subscript consumer deduplication, and `_seed` `CLASS -> INSTANCE` heuristic receiver promotion (preserving `omega_open`).
- `pythonstan/graph/cfg_model.py`, `pythonstan/tcb_core/local_refine/transfer_engine.py`, `transfer_heap_dict.py`: `CertSynth` `B1–B6` formal soundness boundaries for loop constant-key / invariant-key dictionary updates (`InductiveProofGate` verified).
- `pythonstan/untrusted_llm/galois_strat.py` & `pure_llm_baseline.py`: Production constrained System/User prompts and strict JSON schemas.
