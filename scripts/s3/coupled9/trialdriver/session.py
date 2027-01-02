"""Fixed-roster research conductor over the production orchestrator.

A split session measures native admission and K-limited visitation. Only
the C0/CL comparisons instantiate the one-layer ablation. The source parity
test checks the precise differences from the common orchestrator.
"""

from __future__ import annotations

from scripts.s3.coupled9.trialdriver.ablation import _OneLayerStudy, _SplitStudy

from pythonstan.tcb_core import orchestrator as _native
from pythonstan.tcb_core.orchestrator import (
    _DEFAULT_POINTER_OPTIONS,
    _NOOP,
    CallConsumerPublication,
    ConservativeConstraintBuilder,
    ControlFlowGraph,
    FrontendSyntaxResidual,
    GlobalTamperIndexer,
    ImmutableMap,
    InductiveProofGate,
    Mapping,
    Path,
    ProjectSymbolIndex,
    ScopeId,
    Sequence,
    SessionConfiguration,
    SessionOutput,
    SourceSnapshot,
    StmtId,
    _AiOpts,
    _AttributeWindow,
    _budget_event,
    _check_compiled_cfgs,
    _check_refine_deadline,
    _contract_records,
    _contracts,
    _cpu_budget,
    _guided_observation,
    _has_refinable_modules,
    _inject_residual_ports,
    _maybe_collect_closed_entry,
    _merge_overlay_pub,
    _observation_queries,
    _opaque_stmt,
    _owned_backfills,
    _Publication,
    _Redirects,
    _refinable_symbols,
    _Refinement,
    _RefineResult,
    _requires_guided_window,
    _residual_cone,
    _revoke_changed_sources,
    _smt_callbacks,
    _SmtTraffic,
    _syntax_residuals,
    _Telemetry,
    _Val,
    _validate_local_budget,
    ast,
    ast_loader,
    backfill,
    clues,
    discover_entry_roots,
    errors,
    ids,
    immutable_map_from_pairs,
    incremental_solver,
    interproc_slice_runner,
    ir,
    ir_cfg_builder,
    lattice,
    library_surface_v31,
    load_lexically_validated_source,
    make_loop_step_replayer,
    module_qualname_from_path,
    options,
    partial,
    perf_counter_ns,
    process_time_ns,
    protocols,
    routing,
    sha256,
    slicing,
    tac_lowering,
    tm,
    transfer_engine,
    worklist,
)


class AnalysisSession(_native.AnalysisSession):
    def __init__(
        self,
        study,
        scopes: Sequence[ir.IRScopeUnit] = (),
        cfgs: Sequence[ControlFlowGraph] = (),
        *,
        pointer_opts: options.PointerAnalysisOptions = _DEFAULT_POINTER_OPTIONS,
        module_trees: Mapping[ScopeId, ast.Module] | None = None,
    ) -> None:
        """Initialize indices before constructing the points-to solver."""
        intern = self.intern = ids.SessionInternTable()
        self.module_trees = module_trees
        self.residual_ports: dict[str, tuple[ids.PortId, ...]] = {}
        self.entry_point_discovery = pointer_opts.entry_point_discovery
        self.norm = lattice.ConstantQuotientNormalizer(intern, pointer_opts.max_const_quotient_k)
        self.sym_index = ProjectSymbolIndex()
        self._compiled_cfgs = tuple(cfgs)
        self.sym_index.register_module_units(
            scopes, self._compiled_cfgs, intern, module_trees=module_trees
        )
        self.sym_index.finalize_reexports()
        self.tamper_indexer = GlobalTamperIndexer()
        self.tamper_indexer.ingest_initial_scopes(scopes)
        self.backfill_sealed_modules: set[str] = set()
        self.study = study
        solver_type = _OneLayerStudy if study.arm in ("C0", "CL") else _SplitStudy
        self.pt_solver = solver_type(
            intern, self.norm, self.sym_index, self.tamper_indexer, options=pointer_opts
        )
        if isinstance(module_trees, transfer_engine.FrontendModuleSources):
            library_surface_v31.install(self.pt_solver, module_trees)
        self.owned_redirects: _Redirects = {}
        self.contract_snapshot: SourceSnapshot | None = None


def _frontend(
    study,
    root: str,
    metrics: _Telemetry,
    pointer_opts: options.PointerAnalysisOptions = _DEFAULT_POINTER_OPTIONS,
    ai_opts: options.AbstractInterpOptions | None = None,
) -> tuple[
    AnalysisSession, clues.UntrustedClueBundle, SourceSnapshot, tuple[FrontendSyntaxResidual, ...]
]:
    started = perf_counter_ns()
    scopes: list[ir.IRScopeUnit] = []
    cfgs: list[ControlFlowGraph] = []
    hints: list[clues.TypeHintClue] = []
    module_trees: dict[ScopeId, ast.Module] = {}
    config = list(clues.parse_static_config_files(root))
    discover = partial(ast_loader.discover_project_py_files, root)
    snapshot = SourceSnapshot(discover=discover, load=load_lexically_validated_source)
    builder = ir_cfg_builder.IRAndCFGBuilder(_opaque_stmt, typed_context_protocol=True)
    for path in snapshot.paths:
        module = module_qualname_from_path(root, path)
        try:
            loaded = load_lexically_validated_source(path, module)
        except errors.FrontendSyntaxIsolationError as exc:
            event = f"{exc.code}:{module}"
            metrics.record(tm.TelemetryEvent("Frontend", event, tm.TelemetryLevel.WARN, 0.0))
            continue
        ast_hints, ast_config = clues.extract_ast_type_clues(loaded)
        hints.extend(ast_hints)
        config.extend(ast_config)
        tac = tac_lowering.TACLoweringPass(path, options=ai_opts).lower_module(loaded.ast_tree)
        units, graphs = builder.build_module(path, module, loaded.source_code, tac)
        module_trees[units[0].scope_id] = loaded.ast_tree
        scopes.extend(units)
        cfgs.extend(graphs)
        snapshot.record(module, path, loaded.source_sha256)
    payload = tuple(hints), tuple(config)
    bundle = clues.UntrustedClueBundle(*payload, sha256(repr(payload).encode("utf-8")).hexdigest())
    originals = transfer_engine.FrontendModuleSources(module_trees, scopes)
    session = AnalysisSession(
        study, scopes, cfgs, pointer_opts=pointer_opts, module_trees=originals
    )
    residuals = _syntax_residuals(session, scopes, metrics)
    session.residual_ports = _residual_cone(scopes, originals, residuals)
    n_stmts = sum(len(s.stmts) for s in scopes)
    counters = (
        ("total_py_files_discovered", len(snapshot.paths)),
        ("project_stmts_total", n_stmts),
        ("syntax_valid_files_loaded", len(module_trees)),
        ("syntax_residual_stmts", len(residuals)),
    )
    tm.emit_metric_safe(metrics, "Frontend", "load_and_lower", started, counters)
    return session, bundle, snapshot, residuals


def _global(
    session: AnalysisSession,
    config: SessionConfiguration,
    metrics: _Telemetry,
    residuals: tuple[FrontendSyntaxResidual, ...],
) -> protocols.PointsToGraphView:
    if not config.enable_global_base:
        return slicing.ASTDirectGraphView(session.sym_index, session.intern)
    started = perf_counter_ns()
    symbols, trees, intern = session.sym_index, session.module_trees, session.intern
    solver: incremental_solver.IncrementalPointsToSolver = session.pt_solver
    units = tuple(map(symbols.get_scope_unit, symbols.scope_ids_in_project()))
    build = ConservativeConstraintBuilder().build_project_constraints
    pointer_opts: options.PointerAnalysisOptions = config.pointer_opts
    roots = discover_entry_roots(pointer_opts, symbols, intern)
    root_count = len(roots)
    if pointer_opts.entry_point_discovery is options.EntryPointDiscoveryMode.MODULE_TOP_ONLY:
        roots = tuple(root for root in roots if root.open_caller)
    pos = (units, symbols, intern, session.norm)
    constraints = build(*pos, entry_roots=roots, module_trees=trees, pointer_opts=pointer_opts)
    solver.load_constraints(constraints)
    if residuals:
        _inject_residual_ports(session, units)
    steps = solver.solve_to_fixpoint()
    settled = int(solver.settled_publication() is not None)
    stats = (("steps", steps), ("synthesized_entry_roots", root_count), ("settled", settled))
    tm.emit_metric_safe(metrics, "Stage1_Global", "solve", started, stats)
    checker = _contracts(session)
    was_exhausted = solver._budget_exhausted
    if config.seed_injector is not None and solver.observe_seed(
        session, config.seed_injector, metrics
    ):
        started = perf_counter_ns()
        steps = (
            solver.propagate_incremental_delta() if was_exhausted else solver.solve_to_fixpoint()
        )
        replay = (("steps", steps), ("settled", int(solver.settled_publication() is not None)))
        tm.emit_metric_safe(metrics, "Stage1_Global", "seed_replay", started, replay)
    if checker is not None:
        checker.propagate()
        for redirect in solver.active_anchor_redirects():
            if redirect.cert_id in solver.contracts.owned:
                session.owned_redirects[redirect.cert_id] = redirect
        counts = tuple(sorted(solver.contracts.counters.items()))
        tm.emit_metric_safe(
            metrics, "Stage1_Global", "verified_writeback", perf_counter_ns(), counts
        )
    activation = solver.global_activation_counts()
    tm.emit_metric_safe(metrics, "Stage1_Global", "activation", perf_counter_ns(), activation)
    return solver


def _current_global_observation(
    session: AnalysisSession,
    view: protocols.PointsToGraphView,
    revision: object | None,
    traffic: _SmtTraffic,
) -> bool:
    return (
        revision is not None
        and type(view) is (_OneLayerStudy if session.study.arm in ("C0", "CL") else _SplitStudy)
        and view is session.pt_solver
        and traffic.backend is not None
    )


class _RefinementPass(_native._RefinementPass):
    __slots__ = ()

    def _eval_slice(self, query, cut, reads, checked_view):
        plan = self.session.study.schedule
        if query not in plan.mapping:
            return super()._eval_slice(query, cut, reads, checked_view)
        plan.interpreted.append(plan.mapping[query])
        start = process_time_ns()
        result = super()._eval_slice(query, cut, reads, checked_view)
        plan.costs.append(
            (
                process_time_ns() - start,
                result[0].is_truncated,
                result[0].total_ir_stmts,
                result[1].hit_state_watchdog,
            )
        )
        return result

    def _prepare_attributes(
        self,
        queries: tuple[routing.QuerySpec, ...],
        view: protocols.PointsToGraphView,
        interpreter: transfer_engine.LocalAbstractInterpreter,
    ) -> None:
        session, opts, revision = self.session, self.opts, self.expected
        if (
            type(session.sym_index) is not ProjectSymbolIndex
            or self.metrics.sink is not _NOOP
            or opts.traffic is None
        ):
            return
        guided = _guided_observation(session, opts, self.metrics, self.verify_loop)
        if guided is None and _requires_guided_window(opts, self.verify_loop):
            return
        standalone = self._standalone_observation(view) if revision is None else None
        if standalone is None and not _current_global_observation(
            session, view, revision, opts.traffic
        ):
            return
        sites = _observation_queries(
            session,
            queries,
            revision,
            guided=guided is not None,
            wide_calls=opts.settings.can_backfill,
            attribute_donors_only=guided is not None and guided.fixed_proof_attribute,
        )
        if sites:
            self.attributes = _AttributeWindow(
                session,
                interpreter,
                self.snapshot,
                self.sources,
                self.metrics,
                revision,
                session.tamper_indexer.current_epoch(),
                opts.traffic,
                sites,
                standalone=standalone,
                guided=guided,
            )


def _run_cluster(work, task, view, deadline_ns, values, callees, strict=False):
    plan = work.session.study.schedule
    before = work.visited_queries
    loops = _native._run_cluster(work, task, view, deadline_ns, values, callees, strict)
    group = (task.representative_query, *task.dependent_consumers)
    delta = work.visited_queries - before
    if not 0 <= delta <= len(group):
        raise ValueError("invalid native cluster count")
    plan.visits.extend(plan.mapping[q] for q in group[:delta])
    return loops


def _init_refinement_pass(
    session: AnalysisSession, opts: _Refinement, snap: SourceSnapshot, m: _Telemetry, ai: _AiOpts
) -> tuple[_RefinementPass, transfer_engine.LocalAbstractInterpreter, InductiveProofGate]:
    symbols = session.sym_index
    slicer = slicing.MethodSafeBackwardSlicer(symbols, symbols.statement_owner_snapshot)
    interpreter = transfer_engine.LocalAbstractInterpreter()
    gate = InductiveProofGate(m)
    step, verifier = (
        make_loop_step_replayer(transfer_engine.replay_local_stmt, ai),
        gate.measure_verifier(gate.verify_proposal),
    )
    build_cb = interproc_slice_runner.build_trusted_loop_verify_callback
    pos = (symbols, session.intern, session.norm, verifier)
    verify_loop = (
        None if opts.settings.loop_summarizer is None else build_cb(*pos, step_statement=step)
    )
    interpret = partial(
        interpreter.interpret_slice,
        sym_index=symbols,
        intern=session.intern,
        norm=session.norm,
        max_states=opts.settings.max_local_states,
        options=ai,
        module_trees=session.module_trees,
        collect_partition_telemetry=m.slice_collector,
    )
    work = _RefinementPass(session, opts, snap, m, slicer, interpret, verify_loop)
    work.expected = session.pt_solver.settled_publication() if opts.replay is not None else None
    if opts.settings.can_backfill and session.pt_solver._options.batch_additive_backfills:
        work.additions = backfill.AdditiveRound()
    return work, interpreter, gate


def _refine(
    session: AnalysisSession,
    view: protocols.PointsToGraphView,
    opts: _Refinement,
    snapshot: SourceSnapshot,
    metrics: _Telemetry,
    ai_opts: _AiOpts,
    refinement_cpu_ms: int | None = None,
) -> _RefineResult:
    started, verified_loops, exhaustive = (
        perf_counter_ns(),
        0,
        opts.settings.slice_budget[1] >= 100_000,
    )
    work, interpreter, gate = _init_refinement_pass(session, opts, snapshot, metrics, ai_opts)
    queries = session.study.schedule.prepare(
        _refinable_symbols(session),
        view,
        session.intern,
        opts.settings.max_refinement_queries,
        routing.collect_session_queries,
    )
    if queries and opts.settings.enable_global_base:
        work.bridge = worklist.DeterministicProtocolBridge(
            session.sym_index, view, session.intern, session.norm
        )
    tasks = worklist.order_clusters_for_execution(
        worklist.cluster_queries_by_root_producer(queries, work.slicer, view, session.intern)
    )
    ordered = tuple(q for t in tasks for q in (t.representative_query, *t.dependent_consumers))
    work._prepare_attributes(ordered, view, interpreter)
    budget_ms = _cpu_budget(refinement_cpu_ms, exhaustive)
    cpu_start = process_time_ns()
    values, callees, deadline = (
        list[tuple[StmtId, _Val]](),
        list[tuple[StmtId, _Val]](),
        cpu_start + budget_ms * 1_000_000,
    )
    for task in tasks:
        if _check_refine_deadline(deadline, exhaustive):
            break
        verified_loops += _run_cluster(work, task, view, deadline, values, callees, exhaustive)
    work._release()
    if work.additions is not None:
        counts = (("rounds", work.additions.rounds), ("facts", work.additions.expansions))
        metrics.record(
            tm.TelemetryEvent(
                "Stage4_Backfill", "additive_rounds", tm.TelemetryLevel.INFO, 0.0, counts
            )
        )
    _budget_event(refinement_cpu_ms, metrics, ordered, work.visited_queries, cpu_start)
    ov_cnt, ov_callees = _maybe_collect_closed_entry(
        session, view, opts, work, ai_opts, values, callees
    )
    verified_loops += ov_cnt
    if work.attributes is not None:
        work.attributes.capture = None
    if work.slice_stmts or work.watchdog_hits:
        fp = (
            ("slice_stmts_total", work.slice_stmts),
            ("watchdog_state_merges", work.watchdog_hits),
        )
        metrics.record(
            tm.TelemetryEvent("Frontend", "slice_footprint", tm.TelemetryLevel.INFO, 0.0, fp)
        )
    stats = (("local_slices_executed", work.executed), ("inductive_gate_accepted", verified_loops))
    tm.emit_metric_safe(metrics, "Stage2_Local", "refine_queries", started + gate.elapsed_ns, stats)
    refined_values = immutable_map_from_pairs(values)
    analysis = (session.sym_index, view, session.intern, session.tamper_indexer, metrics)
    pub0 = backfill.publish_call_consumer_views(
        callees, ordered, *analysis, allocations=refined_values
    )
    publication = _merge_overlay_pub(pub0, ov_callees)
    owned = _owned_backfills(session.pt_solver, work.records, session.owned_redirects)
    _revoke_changed_sources(session, snapshot, owned, work.sources if ordered else None)
    work._check_publication()
    return refined_values, tuple(work.records), publication


def _run_experiment(
    study,
    project_root: str,
    telemetry: tm.TelemetrySink = _NOOP,
    *,
    config: SessionConfiguration = protocols.DEFAULT_SESSION_CONFIGURATION,
    refinement_cpu_ms: int | None = None,
) -> SessionOutput:
    """Run the configured pipeline, defaulting to deterministic full analysis."""
    _validate_local_budget(refinement_cpu_ms)
    config.validate_collaborators()
    recorder = tm.InMemoryTelemetryRecorder()
    metrics = _Telemetry(recorder, telemetry)
    root = str(Path(project_root).resolve())
    session, bundle, snapshot, residuals = _frontend(
        study, root, metrics, config.pointer_opts, config.ai_opts
    )
    session.contract_snapshot = snapshot
    view = _global(session, config, metrics, residuals)
    seeded = config.enable_global_base and config.seed_injector is not None
    if seeded:
        _check_compiled_cfgs(session.sym_index, session._compiled_cfgs)
    solver = session.pt_solver
    revision, epoch = solver.settled_publication(), session.tamper_indexer.current_epoch()
    if config.enable_local_refine and _has_refinable_modules(session):
        ai_opts: options.AbstractInterpOptions = config.ai_opts or options.AbstractInterpOptions()
        timeouts = config.smt_timeouts(ai_opts.interprocedural_slice_mode)
        traffic = _SmtTraffic() if metrics.sink is _NOOP else None
        pos = (session, metrics, config.prefer_z3, timeouts)
        cbs = _smt_callbacks(*pos, record_branch_proofs=config.can_backfill, traffic=traffic)
        part = config.partition_for(ai_opts.trace_partition_mode)
        refine = _Refinement(config, *cbs, part, traffic)
        refined = _refine(session, view, refine, snapshot, metrics, ai_opts, refinement_cpu_ms)
        if seeded:
            _check_compiled_cfgs(session.sym_index, session._compiled_cfgs)
        if (refine.replay is not None or refined[1]) and revision is not None:
            # The transactional refine path checks its own successive publications.
            revision, epoch = solver.settled_publication(), session.tamper_indexer.current_epoch()
    else:
        _revoke_changed_sources(session, snapshot)
        refined = ImmutableMap.empty(), (), CallConsumerPublication()
    ident = (root, session.intern, session.norm, session.sym_index, session.tamper_indexer)
    values, records, calls = refined
    records = _contract_records(session, records, snapshot)
    if solver._plan and solver._plan.positive_events:
        from pythonstan.tcb_core.gates.witness_publication_v31 import supplement

        supplement(session)
    ev, pub = (
        (bundle, values, records, recorder.events(), residuals),
        (recorder.build_activation_counters(), calls.targets, calls.overlays),
    )
    redirects, cfgs = session.owned_redirects.copy(), session._compiled_cfgs if seeded else None
    live = _Publication(solver, revision, epoch, snapshot, list(records), redirects, cfgs)
    live.checked_backfills()
    return SessionOutput(*ident, solver, *ev, *pub, _publication=live)
