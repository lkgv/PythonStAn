"""Reconstruct finite registry and callback paths at their original IR sites.

A direction is an address into a source-derived relation, never a grant.
Statement identities are local to a build. Use lexical owner, operation
and full span to identify the proof across build modes. No digest alone
opens a site, supplies a target, or licenses an Exact value.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import sha256
from json import dumps
from time import process_time_ns

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates.indirection_v31.registry_table import Scanner
from pythonstan.tcb_core.gates.indirection_v31.relay_v31 import Relay
from pythonstan.tcb_core.gates.indirection_v31.route_labels import stable
from pythonstan.tcb_core.gates.proof_index_v31 import _span
from pythonstan.tcb_core.gates.sketch_site_v31 import Refused, norm, numbers, require
from pythonstan.tcb_core.gates.witness_evidence_v31 import Origin, Receiver, Step
from pythonstan.tcb_core.gates.witness_family_v31 import _public
from pythonstan.tcb_core.gates.witness_table_v31 import Event, var
from pythonstan.tcb_core.options import ContractKind, ContractQuery

FAMILIES = (
    "registry",
    "provided",
    "classuse",
    "literal",
    "wrapped",
    "handoff",
    "classtable",
    "branchalias",
    "relay",
    "backward",
    "delayed",
    "subscriber",
    "components",
    "widgets",
    "importstring",
    "configured",
    "selected",
    "callbackgraph",
    "bound",
    "variadic",
    "keywordflow",
    "unpack",
    "preference",
)


def symbol(q):
    return _public(q.replace(".<locals>.", ".nested."))


@dataclass(frozen=True, slots=True)
class Direction:
    host: str
    span: tuple
    target: str
    channel: str
    proof: str

    def query(self):
        return ContractQuery(
            self.host,
            ContractKind.CHAIN_EVENT,
            ".".join(map(str, self.span)),
            ("path=" + self.channel, "target=" + self.target, "trace=" + self.proof),
        )

    @classmethod
    def request(cls, q):
        require(len(q.members) == 3, "members")
        name, value, proof = q.members
        require(name.startswith("path=") and name[5:] in FAMILIES, "channel")
        require(value.startswith("target=") and symbol(value[7:]) and symbol(q.scope), "symbol")
        require(
            len(proof) == 70
            and proof.startswith("trace=")
            and set(proof[6:]) <= set("0123456789abcdef"),
            "trace",
        )
        candidate = cls(q.scope, numbers(q.subject), value[7:], name[5:], proof[6:])
        require(candidate.query() == q, "encoding")
        return candidate


def identify(w, channel, row):
    steps = []
    for action, sid, label in row.path:
        body, stmt = w.layout[sid]
        steps.append((action, norm(body.qualname), type(stmt).__name__, _span(stmt), norm(label)))
    steps = list(stable(steps))
    data = dumps([channel, row.family, row.gaps, steps], separators=(",", ":")).encode()
    return Direction(
        norm(row.caller), row.span, norm(row.target), channel, sha256(data).hexdigest()
    ), steps


def _construct(w, channel, focus):
    if channel == "registry":
        scanner = Scanner(w)
        rows = list(scanner.scan(focus))
        stats = scanner.stats
    elif channel == "provided":
        from pythonstan.tcb_core.gates.indirection_v31.explicit_key import Scanner as Provided

        scanner = Provided(w)
        rows = list(scanner.scan(focus))
        stats = scanner.stats
    elif channel == "branchalias":
        from pythonstan.tcb_core.gates.indirection_v31.branch_alias import Scanner as BranchAlias

        graph = BranchAlias(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "classtable":
        from pythonstan.tcb_core.gates.indirection_v31.class_table import Scanner as ClassTable

        graph = ClassTable(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "relay":
        scanner = Relay(w)
        # This is a forward registration fixpoint. Account for the entire
        # index even if the requested rows are a singleton.
        rows = scanner.run()
        stats = scanner.count
    elif channel == "backward":
        from pythonstan.tcb_core.gates.indirection_v31.backward import Search

        search = Search(w)
        rows = search.scan(focus)
        stats = search.stats
    elif channel == "components":
        from pythonstan.tcb_core.gates.indirection_v31.components_v31 import (
            DISCOVERY,
            Scanner as ComponentScanner,
        )

        graph = ComponentScanner(w, DISCOVERY)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "widgets":
        from pythonstan.tcb_core.gates.indirection_v31.widgets_v31 import (
            DISCOVERY,
            Scanner as WidgetScanner,
        )

        graph = WidgetScanner(w, DISCOVERY)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "subscriber":
        from pythonstan.tcb_core.gates.indirection_v31.subscriber_routes import Routes

        graph = Routes(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "delayed":
        from pythonstan.tcb_core.gates.indirection_v31.deferred_routes import project

        batch = project(w, focus)
        rows = batch.rows
        stats = batch.stats
    else:
        return _directed(w, channel, focus)
    return rows, stats


def _directed(w, channel, focus):
    if channel == "callbackgraph":
        from pythonstan.tcb_core.gates.indirection_v31.callbackgraph import Scanner as Callbacks

        graph = Callbacks(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "handoff":
        from pythonstan.tcb_core.gates.indirection_v31.handoff import Scanner as Handoff

        graph = Handoff(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "wrapped":
        from pythonstan.tcb_core.gates.indirection_v31.returned_wrapper import Scanner as Wrapped

        graph = Wrapped(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "literal":
        from pythonstan.tcb_core.gates.indirection_v31.literal_routes import Scanner as Literal

        graph = Literal(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "preference":
        from pythonstan.tcb_core.gates.indirection_v31.preference_v31 import Scanner as Preference

        graph = Preference(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "bound":
        from pythonstan.tcb_core.gates.indirection_v31.bound_callback import Scanner as Bound

        graph = Bound(w)
        rows = graph.scan(focus)
        stats = graph.stats
    else:
        return _continuation(w, channel, focus)
    return rows, stats


def _continuation(w, channel, focus):
    if channel == "keywordflow":
        from pythonstan.tcb_core.gates.indirection_v31.keywordflow import Scanner as KeywordFlow

        graph = KeywordFlow(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "unpack":
        from pythonstan.tcb_core.gates.indirection_v31.unpack_call import Scanner as Unpack

        graph = Unpack(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "variadic":
        from pythonstan.tcb_core.gates.indirection_v31.variadic_use import Scanner as Variadic

        graph = Variadic(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "selected":
        from pythonstan.tcb_core.gates.indirection_v31.selected import Scanner as Selected

        graph = Selected(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "configured":
        from pythonstan.tcb_core.gates.indirection_v31.configured_v31 import Scanner as Configured

        graph = Configured(w)
        rows = graph.scan(focus)
        stats = graph.stats
    elif channel == "importstring":
        from pythonstan.tcb_core.gates.indirection_v31.importstring_v31 import (
            Scanner as ImportScanner,
        )

        graph = ImportScanner(w)
        rows = graph.scan(focus)
        stats = graph.stats
    else:
        raise ValueError("Unknown producer path")
    return rows, stats


def _charge(channel, rows, stats, count):
    if channel in ("classtable", "branchalias"):
        count.update(
            {
                "producer_" + channel + "_" + key: value
                for key, value in stats.items()
                if key not in {"native_binds", "enumeration_limit", "rows"}
            }
        )
    elif channel == "keywordflow":
        for label, n in stats.items():
            if label not in {"native_binds", "caller_candidates", "caller_bindings", "path_limit"}:
                count["producer_keywordflow_" + label] += n
    elif channel == "unpack":
        for label, n in stats.items():
            if label != "native_binds":
                count["producer_unpack_" + label] += n
    else:
        _charge_others(channel, rows, stats, count)


def _charge_others(channel, rows, stats, count):
    if channel == "variadic":
        for label, n in stats.items():
            if label.startswith(("skip_", "refused_", "bad_")) or label in (
                "entry_binds",
                "provider_entries",
                "exit_binds",
                "considered",
                "class_checks",
                "shape_trials",
            ):
                count["producer_variadic_" + label] += n
    elif channel == "configured":
        count["producer_configured_alias"] += sum(r.family == "configured.alias" for r in rows)
        count["producer_configured_class"] += sum(r.family == "configured.class" for r in rows)
    elif channel == "importstring":
        for name, value in stats.items():
            if name in {"considered", "failed_binds", "native_success", "unresolved_selector"} or (
                name.endswith("_limit")
                and name not in {"round_limit", "context_limit", "width_limit", "path_limit"}
            ):
                count["producer_importstring_" + name] += value


def proposals(w, channel, focus, count):
    start = process_time_ns()
    rows, stats = _construct(w, channel, focus)
    _charge(channel, rows, stats, count)
    prefix = "producer_" + channel + "_"
    count[prefix + "enumerated"] += len(rows)
    count[prefix + "native_binds"] += stats["native_binds"]
    count[prefix + "index_ns"] += process_time_ns() - start
    for name in (
        "rejected_arity",
        "arity_rejected",
        "open_conflict_rejected",
        "unresolved_arity",
        "round_limit",
        "context_limit",
        "searched",
        "roots",
        "explored",
        "width_limit",
        "depth_1",
        "depth_2",
        "depth_3",
        "caller_candidates",
        "caller_bindings",
        "contradiction",
        "unsupported",
        "existential",
        "external_templates",
        "fully_shaped",
        "candidate_paths",
        "subscription_inputs",
        "dispatch_inputs",
        "subscription_roots",
        "subscription_activation",
        "enumeration_limit",
        "path_limit",
        "constructor_rejected",
    ):
        if stats.get(name):
            count[prefix + name] += stats[name]
    return rows


def reason(w, row):
    """Allow unresolved host entry. Require an actual binding at every call."""
    limit = 96 if row.family in ("class.static", "class.bound") else 64
    if row.statement not in w.layout or not row.path or len(row.path) > limit:
        return "unlinked"
    host, stmt = w.layout[row.statement]
    if (
        not isinstance(stmt, ir.IRCallStmt)
        or host.qualname != row.caller
        or _span(stmt) != row.span
        or stmt.stmt_id in host.compiler_only_dispatch_ids
    ):
        return "location"
    if (
        not symbol(norm(row.caller))
        or not symbol(norm(row.target))
        or len(w.keys.get(row.target, ())) != 1
        or len(w.keys.get(row.caller, ())) != 1
        or row.target in w.lens.ambiguous
        or row.caller in w.lens.ambiguous
    ):
        return "unknown"
    homes = {host.scope_id, w.keys[row.target][0].scope_id}
    for step in row.path:
        if step.site not in w.layout:
            return "link"
        homes.add(w.layout[step.site][0].scope_id)
        if step.operation in {"open-bind", "open-arity", "assume-empty"}:
            return "arity"
    for uid in homes:
        u = w.units[uid]
        if u.module_qualname in w.tainted or not symbol(norm(u.module_qualname)):
            return "foreign"
    if set(row.gaps).intersection({"unknown-unpack", "empty-unpack"}):
        return "arity"
    return None


def signed_target(row):
    """For constructors require an actual bound initializer as the endpoint."""
    return any(
        edge.operation == "bind" and edge.site == row.statement and edge.symbol == row.target
        for edge in row.path
    )


def _focus(w, requests):
    """Drop normalized symbol collisions, including src-layout aliases."""
    names = defaultdict(list)
    for u in w.units.values():
        names[norm(u.qualname)].append(u)
    keys = defaultdict(set)
    for key in requests:
        if len(names[key.host]) == 1 and len(names[key.target]) == 1:
            keys[names[key.host][0].scope_id].add(key.span)
    return {
        st.stmt_id
        for uid, positions in keys.items()
        for st in w.units[uid].stmts
        if isinstance(st, ir.IRCallStmt) and _span(st) in positions
    }


def production_view(world, count):
    """Rebuild source candidates in the same domain as production-only guidance.

    Use the already parsed module objects and point to the identical IR units.
    This view can propose a positive route. The original world retains every
    collision, blocked location, operand, live evidence and final veto.
    """
    from pythonstan.frontend.semantic_index_v31 import Lens, production
    from pythonstan.tcb_core.gates.witness_world_v31 import World

    t = process_time_ns()
    lens = world.lens
    names = {q for q in lens.modules if production(q)}
    if len(names) == len(lens.modules):
        return world
    triples = [(q, lens.modules[q], q in lens.packages) for q in sorted(names)]
    # Retain a dependency on the entire original snapshot including tests.
    view = Lens.from_trees(triples, {q: lens.digest for q in names})
    units = {sid: u for sid, u in world.units.items() if u.module_qualname in names}
    restricted = World(view, units, world.tainted)
    count["producer_filtered_modules"] += len(lens.modules) - len(names)
    count["producer_production_ns"] += process_time_ns() - t
    return restricted


def _resolve(w, channel, requests, count, *, view=None):
    if view is None:
        view = production_view(w, count)
    sites = _focus(w, requests)
    if not sites:
        return {}
    result = {}
    for row in proposals(view, channel, sites, count):
        if row.statement not in sites:
            continue
        count["producer_inspected"] += 1
        if reason(view, row) or not signed_target(row) or (view is not w and reason(w, row)):
            count["producer_structural_refused"] += 1
            continue
        addr, _ = identify(w, channel, row)
        if addr not in requests:
            continue
        if addr in result:
            result[addr] = None
            count["producer_ambiguous"] += 1
        else:
            result[addr] = row
    return result


def _guard_family(engine, row):
    """Replay any additional operand checks required by this path family."""
    if row.family.startswith("selected."):
        from pythonstan.tcb_core.gates.indirection_v31.selected import guard

        guard(engine, row)
    if row.family.startswith("handoff."):
        from pythonstan.tcb_core.gates.indirection_v31.handoff import guard

        guard(engine, row)
    if row.family.startswith("wrapped."):
        from pythonstan.tcb_core.gates.indirection_v31.returned_wrapper import guard

        guard(engine, row)
    if row.family.startswith("literal."):
        from pythonstan.tcb_core.gates.indirection_v31.literal_routes import guard

        guard(engine, row)
    if row.family.startswith("branchalias."):
        from pythonstan.tcb_core.gates.indirection_v31.branch_alias import guard

        guard(engine, row)
    if row.family.startswith("classtable."):
        from pythonstan.tcb_core.gates.indirection_v31.class_table import guard

        guard(engine, row)
    if row.family.startswith("bound."):
        from pythonstan.tcb_core.gates.indirection_v31.bound_callback import check_receiver

        check_receiver(engine, row)
    if row.family.startswith("keywordflow."):
        from pythonstan.tcb_core.gates.indirection_v31.keywordflow import guard

        guard(engine, row)
    if row.family.startswith("unpack."):
        from pythonstan.tcb_core.gates.indirection_v31.unpack_call import guard

        guard(engine, row)


def _admit(engine, idx, row):
    require(row is not None, "unavailable")
    w = engine.world
    u, call = w.layout[row.statement]
    (target,) = w.keys[row.target]
    require(target.kind is ir.ScopeKind.FUNCTION, "callable")
    site = row.statement
    require(site not in engine.ev.closed, "closed")
    require(var(u.scope_id, call.func_var) not in engine.ev.known, "closed_operand")
    _guard_family(engine, row)
    if row.family.startswith("variadic."):
        load = w.single(u, call.func_var)
        require(
            isinstance(load, ir.IRLoadAttr)
            and var(u.scope_id, load.base_var) not in engine.ev.known,
            "closed_receiver",
        )
        for step in row.path:
            if step.operation == "update-operand":
                owner, update = w.layout[step.site]
                value = w.single(owner, update.func_var)
                require(
                    isinstance(value, ir.IRLoadAttr)
                    and var(owner.scope_id, value.base_var) not in engine.ev.known,
                    "closed_provider",
                )
    key = site, target.scope_id
    if key in engine.table.events or (site, target.qualname) in engine.ev.exact:
        return "covered"
    proof = Origin(None, None, idx, tuple(Step(x.site, x.operation, x.symbol) for x in row.path))
    parent = w.units.get(target.parent_scope_id)
    cls = parent.qualname if parent and parent.kind is ir.ScopeKind.CLASS else target.qualname
    ev = Event(
        site, u.scope_id, target.scope_id, "producer_" + row.family, Receiver(cls, None), proof
    )
    # This rule supplies only a possible invocation. There is no caller
    # activation, heap write, result type, implicit receiver or strong read.
    engine.table.events[key] = ev
    return "accepted"


def _separate(engine, source, count):
    """Resolve terminal channels on the original plan indices in a fixed order."""
    contexts = [(i, q) for i, q in source if q.members and q.members[0] == "path=context"]
    if contexts:
        from pythonstan.tcb_core.gates.indirection_v31 import with_context_release

        selected = {i for i, _ in contexts}
        source = [(i, q) for i, q in source if i not in selected]
        with_context_release.release(engine, contexts, count)
    carriers = [(i, q) for i, q in source if q.members and q.members[0] == "path=carrier"]
    if carriers:
        from pythonstan.tcb_core.gates.indirection_v31 import field_publication

        selected = {i for i, _ in carriers}
        source = [(i, q) for i, q in source if i not in selected]
        field_publication.release(engine, carriers, count)
    dynamic = [(i, q) for i, q in source if q.members and q.members[0] == "path=classuse"]
    if dynamic:
        from pythonstan.tcb_core.gates.indirection_v31 import class_use

        addressed = {i for i, _ in dynamic}
        source = [(i, q) for i, q in source if i not in addressed]
        class_use.release(engine, dynamic, count)
    lookups = [(i, q) for i, q in source if q.members and q.members[0] == "path=lookup"]
    if lookups:
        from pythonstan.tcb_core.gates.indirection_v31 import lookup

        selected = {i for i, _ in lookups}
        source = [(i, q) for i, q in source if i not in selected]
        lookup.release(engine, lookups, count)
    references = [(i, q) for i, q in source if q.members and q.members[0] == "path=reference"]
    if references:
        from pythonstan.tcb_core.gates.indirection_v31 import direct_reference

        assigned = {i for i, _ in references}
        source = [(i, q) for i, q in source if i not in assigned]
        direct_reference.release(engine, references, count)
    enclosed_requests = [(i, q) for i, q in source if q.members and q.members[0] == "path=enclosed"]
    if enclosed_requests:
        from pythonstan.tcb_core.gates.indirection_v31 import enclosed

        claimed = {i for i, _ in enclosed_requests}
        source = [(i, q) for i, q in source if i not in claimed]
        enclosed.release(engine, enclosed_requests, count)
    implicit = [(i, q) for i, q in source if q.members and q.members[0] == "path=implicit"]
    if implicit:
        from pythonstan.tcb_core.gates.indirection_v31 import protocol_release

        selected = {i for i, _ in implicit}
        source = [(i, q) for i, q in source if i not in selected]
        protocol_release.release(engine, implicit, count)
    return source


def _directions(engine, source, count):
    pending = defaultdict(dict)
    for idx, q in source:
        try:
            d = Direction.request(q)
            require(d not in pending[d.channel], "duplicate")
            pending[d.channel][d] = idx
        except Refused as e:
            count["producer_refused"] += 1
            count["producer_reason_" + str(e)] += 1
    view = production_view(engine.world, count) if pending else None
    for channel, questions in pending.items():
        matches = _resolve(engine.world, channel, questions, count, view=view)
        for key, idx in questions.items():
            try:
                status = _admit(engine, idx, matches.get(key))
            except Refused as e:
                status = "refused"
                count["producer_reason_" + str(e)] += 1
            count["producer_" + status] += 1


def _installed(engine, plan, installed, count):
    if installed:
        from pythonstan.tcb_core.gates.indirection_v31 import installation_plan

        result = installation_plan.prepare(engine, plan.queries, enabled=True)
        for row in result.events:
            assert not row.exact and row.proof.anchor is None and row.receiver.ident is None
            assert (row.site, row.target) not in engine.table.events
            engine.table.events[row.site, row.target] = row
        acquired = len(result.events)
        covered = result.counts["denied_covered"]
        count["producer_accepted"] += acquired
        count["producer_covered"] += covered
        count["producer_refused"] += len(installed) - acquired - covered
        count.update({"producer_installed_" + k: v for k, v in result.counts.items()})


def release(engine, plan):
    source = [(i, q) for i, q in enumerate(plan.queries) if q.kind is ContractKind.CHAIN_EVENT]
    if not source or engine.table.stop:
        return
    t = process_time_ns()
    count = Counter(producer_attempts=len(source))
    source = _separate(engine, source, count)
    installed = [
        (i, q)
        for i, q in source
        if q.members and q.members[0] in ("path=installed_access", "path=installed_call")
    ]
    if installed:
        stored = {i for i, _ in installed}
        source = [(i, q) for i, q in source if i not in stored]
    _directions(engine, source, count)
    _installed(engine, plan, installed, count)
    count["producer_cpu_ns"] += process_time_ns() - t
    engine.table.count.update(count)
