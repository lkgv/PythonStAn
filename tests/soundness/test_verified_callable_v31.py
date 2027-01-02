"""Synthetic checks for non-local callable-instance use and revocation."""

from dataclasses import replace
from unittest.mock import patch

import pytest

from pythonstan.clients_and_eval.call_graph_client import (
    CallGraphClient,
    canonical_call_pair,
)
from pythonstan.tcb_core.gates import verified_callable_v31 as verifier
from pythonstan.tcb_core.gates import witness_publication_v31 as publication
from pythonstan.tcb_core.gates.witness_authority_v31 import UseCertificate
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.options import (
    EntryPointDiscoveryMode,
    FixpointPlan,
    PointerAnalysisOptions,
)
from pythonstan.tcb_core.orchestrator import DemandDrivenOrchestrator

CORE = """class Convert:
    def __call__(self, x): return x
handler = Convert()
"""
APP = """from core import handler as convert
def run(): return convert(7)
run()
"""
INIT = CORE.replace(
    "    def __call__", "    def __init__(self, n): self.n=n\n    def __call__"
).replace("= Convert()", "= Convert(9)")
METHOD = """from core import handler as convert
class Client:
    def run(self): return convert(7)
c = Client()
c.run()
"""
PAIR = "entry.run", "core.Convert.__call__"


def snapshot(s):
    return (
        s.settled_publication(),
        dict(s._vals),
        dict(s._call_evidence),
        dict(s._constructed_instances),
        {k: tuple(v) for k, v in s._calls_by_stmt.items()},
        {k: tuple(v) for k, v in s._out_edges.items()},
        tuple(s._intern._slots),
        tuple(s._intern._atoms),
        tuple(s._intern._ports),
        frozenset(s._frames.routes),
    )


def run(
    tmp_path,
    core=CORE,
    entry=APP,
    *,
    extra=None,
    closed=False,
    conditional=False,
    change=None,
    control=False,
    external=False,
):
    for name, text in {"core": core, "entry": entry, **(extra or {})}.items():
        if text:
            file = tmp_path.joinpath(*name.split(".")).with_suffix(".py")
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
    plan = FixpointPlan(
        positive_events=True,
        independent_stages=True,
        decorated_seeds=True,
        demand_property_calls=True,
        conditional_events=conditional,
    )
    mode = {"entry_point_discovery": EntryPointDiscoveryMode.MODULE_TOP_ONLY} if closed else {}
    opts = PointerAnalysisOptions(
        fixpoint=plan, separate_decorator_returns=True, external_library_callers=external, **mode
    )
    release = verifier.release

    def capture(gate, plan):
        if control:
            return
        if change:
            change(gate)
        before = snapshot(gate.s)
        release(gate, plan)
        assert snapshot(gate.s) == before

    with patch.object(verifier, "release", capture):
        out = DemandDrivenOrchestrator().run_project(
            str(tmp_path),
            enable_smt=False,
            enable_local_refine=False,
            enable_backfill=False,
            max_refinement_queries=0,
            pointer_opts=opts,
        )
    assert publication.current(out.pt_solver)
    return out


def exact(edges):
    return {
        (*canonical_call_pair(e.caller_scope, e.callee_qualname), e.callsite_line)
        for e in edges
        if e.provenance == "Exact"
    }


def both(out):
    raw = exact(out.pt_solver.call_edges())
    client = exact(CallGraphClient().extract_call_graph(out, current=True))
    return raw & client


def certificate(out):
    s = out.pt_solver
    result = publication.current(s)
    (proof,) = (p for p in result.certificates if p.family == "ModuleCallable")
    assert type(proof) is UseCertificate
    assert (
        proof.current(s) and proof.frame_current(s) and proof.supports(proof.event, result.source)
    )
    assert proof.event.exact and proof.event.proof.request is None
    assert all(not value.v_heur for _, value in proof.inputs)
    assert all(site >= 0 for _, _, site in proof.frames)
    assert any(
        owner is proof and site == proof.event.site
        for owner, site, _ in s.contracts.supported_calls(s)
    )
    return proof


def test_independent_copy_does_not_consume_residuals(tmp_path):
    base = run(tmp_path, control=True)
    out = run(tmp_path)
    s = out.pt_solver
    proof = certificate(out)
    pos = (*PAIR, 2)
    assert pos not in exact(base.pt_solver.call_edges())
    assert pos not in exact(CallGraphClient().extract_call_graph(base, current=True))
    assert pos in both(out)
    assert s._vals == base.pt_solver._vals
    assert s._call_evidence == base.pt_solver._call_evidence
    assert s._out_edges == base.pt_solver._out_edges
    assert len(proof.fingerprint.ast_hashes) == 2
    event = proof.event
    steps = event.proof.path
    assert [t.operation for t in steps] == ["allocation", "import", "ingress", "instance_call"]
    current = dict(proof.inputs)
    src, imp = steps[0].site, steps[1].site
    slots = s._intern._slot_map
    called = slots[ids.make_call_target_slot_desc(event.site)]
    producer = slots[ids.make_anchor_slot_desc(src)]
    alias = s._native_method_copy_source(called)
    root = s._native_method_copy_source(alias)
    assert s._native_method_copy_source(root) == producer == event.proof.anchor
    assert all(
        current[i].v_exact.contains(event.receiver.ident) for i in (producer, root, alias, called)
    )
    assert current[called] == current[alias] and current[root] == current[producer]
    assert {s._intern.get_port(p) for p in current[called].omega_open} == {
        ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, src),
        ids.OpenBoundaryPort(ids.OpenPortKind.EXT_OPEN_TOP, imp),
        ids.OpenBoundaryPort(ids.OpenPortKind.UNRESOLVED_CONFIG, imp),
    }
    metrics = dict(publication.current(s).metrics)
    assert metrics["callable_positive_alongside_omega"] == metrics["callable_imported"] == 1


@pytest.mark.parametrize(
    "case",
    [
        "global",
        "producer_alias",
        "consumer_alias",
        "package",
        "forwarded",
        "remote",
        "constructor",
        "inherited",
        "method",
        "keyword",
        "local_argument",
        "two_entries",
        "unrelated",
        "after_declaration",
        "unrelated_store",
        "default",
    ],
)
def test_paths(tmp_path, case):
    kwargs = {}
    expected, line = PAIR, 2
    if case == "global":
        kwargs.update(core=CORE + "def run(): return handler(7)\nrun()\n", entry=None)
        expected, line = ("core.run", PAIR[1]), 4
    elif case == "producer_alias":
        kwargs.update(core=CORE + "x=handler\n", entry=APP.replace("import handler", "import x"))
    elif case == "consumer_alias":
        kwargs.update(entry=APP.replace("handler as convert", "handler\nconvert=handler"))
        line = 3
    elif case == "package":
        kwargs.update(
            core=None,
            entry=APP.replace("core import handler", "pkg import one"),
            extra={"pkg.__init__": "from .impl import handler as one\n", "pkg.impl": CORE},
        )
        expected = "entry.run", "pkg.impl.Convert.__call__"
    elif case == "forwarded":
        kwargs.update(
            entry=APP.replace("run()", "run(x)", 1)
            .replace("convert(7)", "convert(x)")
            .replace("\nrun()", "\nrun(7)"),
            closed=True,
        )
    elif case == "remote":
        kwargs.update(
            entry=APP.rsplit("run()", 1)[0],
            extra={"app": "from entry import run as start\nstart()\n"},
        )
    elif case == "constructor":
        kwargs.update(core=INIT)
    elif case == "inherited":
        kwargs.update(
            core=CORE.replace(
                "handler = Convert()", "class Child(Convert): pass\nhandler = Child()"
            )
        )
    elif case == "method":
        kwargs.update(entry=METHOD)
        expected, line = ("entry.Client.run", PAIR[1]), 3
    elif case == "keyword":
        kwargs.update(
            core=CORE.replace("self, x", "self, *, x"),
            entry=APP.replace("convert(7)", "convert(x=7)"),
        )
    elif case == "local_argument":
        kwargs.update(entry=APP.replace("return convert(7)", "n=7; return convert(n)"))
    elif case == "two_entries":
        kwargs.update(entry=APP.replace("\nrun()", "\ndef enter(): return run()\nenter()"))
    elif case == "unrelated":
        kwargs.update(
            extra={"other": "class Extra:\n    def clean(self): self.unrelated=False\n"}
        )
    elif case == "after_declaration":
        kwargs.update(
            entry="def run(): return convert(7)\nfrom core import handler as convert\nrun()\n"
        )
        line = 1
    elif case == "unrelated_store":
        kwargs.update(extra={"other": "def write(obj): obj.unrelated=0\n"})
    elif case == "default":
        kwargs.update(
            core=CORE.replace("self, x", "self, x=7"),
            entry=APP.replace("convert(7)", "convert()"),
        )
    out = run(tmp_path, **kwargs)
    proof = certificate(out)
    assert (*expected, line) in both(out)
    if case in {"two_entries", "constructor"}:
        assert len(proof.frames) == 2
    if case == "package":
        assert sum(p.operation == "import" for p in proof.event.proof.path) == 2
    if case == "method":
        uid, version, site = proof.frames[0]
        assert version == 1 and (uid, site, version) in out.pt_solver._frames.routes


@pytest.mark.parametrize(
    "core,entry,other",
    [
        (CORE, APP.rsplit("run()", 1)[0], ""),
        (CORE, APP.replace("\nrun()", "\nif False: run()"), ""),
        (CORE, APP.replace("\nrun()", "\ndef never(): run()"), ""),
        (CORE, APP.replace("return convert", "return False and convert"), ""),
        (CORE, "def run(): return convert(7)\nrun()\nfrom core import handler as convert\n", ""),
        (CORE, APP.replace("convert(7)", "convert()"), ""),
        (CORE, APP.replace("convert(7)", "convert(7,x=9)"), ""),
        (CORE, APP.replace("convert(7)", "convert(*args)"), ""),
        (CORE, APP.replace("convert(7)", "convert(unknown())"), ""),
        (CORE, APP.replace("return convert", "x=missing; return convert"), ""),
        (CORE, APP.replace("return convert", "1/0; return convert"), ""),
        (CORE, APP + "convert=other()\n", ""),
        (CORE, APP + "def mutate():\n    global convert\n    convert=other()\n", ""),
        (CORE, APP + "del convert\n", ""),
        (CORE, "from unknown import *\n" + APP, ""),
        (CORE + "handler=other()\n", APP, ""),
        (CORE + "Convert.__call__=other\n", APP, ""),
        (CORE + "handler.__call__=other\n", APP, ""),
        (CORE + "del handler\n", APP, ""),
        (CORE + "setattr(Convert,'__call__',other)\n", APP, ""),
        (CORE + "def change(obj): obj.__call__=other\n", APP, ""),
        (
            CORE
            + "class B:\n    def change(self): self.__call__=other\nclass Both(Convert,B): pass\n",
            APP,
            "",
        ),
        (
            CORE.replace(
                "    def __call__", "    def __new__(cls): return None\n    def __call__"
            ),
            APP,
            "",
        ),
        (
            CORE.replace(
                "    def __call__", "    def __init__(self): assert False\n    def __call__"
            ),
            APP,
            "",
        ),
        (
            CORE.replace("    def __call__", "    def __init__(self): 1/0\n    def __call__"),
            APP,
            "",
        ),
        (
            CORE.replace(
                "    def __call__", "    def __getattribute__(self,k): pass\n    def __call__"
            ),
            APP,
            "",
        ),
        ("def replace(cls): return str\n@replace\n" + CORE, APP, ""),
        (
            "def replace(f): return 3\n"
            + CORE.replace("    def __call__", "    @replace\n    def __call__"),
            APP,
            "",
        ),
        (
            "class Meta(type):\n    def __call__(self): return None\n"
            + CORE.replace("Convert:", "Convert(metaclass=Meta):"),
            APP,
            "",
        ),
        ("handler=Convert()\n" + CORE.split("handler")[0], APP, ""),
        ("import entry\n" + CORE, APP, ""),
        ("import other\n" + CORE, APP, "import entry\n"),
        (CORE, APP, "def poison(o): o.handler=other\n"),
        (CORE, APP, "def poison(o): o.convert=other\n"),
        (CORE, APP, "import entry\nentry.run=other\n"),
        (CORE, APP, "import core\ncore.handler=other\n"),
        (CORE, APP, "import core\nsetattr(core,'handler',other)\n"),
        (CORE, APP, "import core\ncore.__dict__['handler']=other\n"),
        (CORE, APP, "import sys\nsys.modules['core']=other\n"),
    ],
)
def test_no_authority(tmp_path, core, entry, other):
    s = run(tmp_path, core, entry, extra={"other": other}, conditional=True).pt_solver
    result = publication.current(s)
    assert not any(p.family == "ModuleCallable" for p in result.certificates)
    assert not any(e.operation == "instance_call" and e.exact for e in result.proof)


def _locations(s):
    by_name = {u.qualname: u for u in s._scopes.values()}
    source, target = by_name["core"], by_name["entry.run"]
    slots = s._intern._slot_map

    def var(unit, key):
        return slots[ids.make_var_slot_desc(by_name[unit].scope_id, key)]

    ctor = next(t for t in source.stmts if getattr(t, "func_var", None) == "Convert")
    use = next(t for t in target.stmts if getattr(t, "func_var", None) == "convert")
    return {
        "alias": var("entry", "convert"),
        "binding": var("core", "handler"),
        "method": var("core.Convert", "__call__"),
        "caller": var("entry", "run"),
        "source": var("core", "Convert"),
        "argument": var("entry.run", use.pos_args[0][0]),
        "factory": slots[ids.make_call_target_slot_desc(ctor.stmt_id)],
        "allocation": slots[ids.make_anchor_slot_desc(ctor.stmt_id)],
        "callee": slots[ids.make_call_target_slot_desc(use.stmt_id)],
        "result": slots[ids.make_anchor_slot_desc(use.stmt_id)],
    }


@pytest.mark.parametrize(
    "change",
    [
        "mixed_alias",
        "mixed_binding",
        "mixed_allocation",
        "mixed_callee",
        "mixed_method",
        "mixed_argument",
        "mixed_caller",
        "mixed_factory",
        "mixed_source",
        "foreign_alias",
        "foreign_callee",
        "foreign_binding",
        "foreign_allocation",
        "foreign_argument",
        "second_alias",
        "second_callee",
        "wrong_origin",
        "no_edge",
        "suspended",
        "missing_route",
    ],
)
def test_no_promotion_after_operand_contamination(tmp_path, change):
    def contaminate(gate):
        s = gate.s
        slots = _locations(s)
        if change.startswith(("mixed_", "foreign_", "second_")):
            action, label = change.split("_")
            slot = slots[label]
            val = s._vals[slot]
            if action == "mixed":
                val = replace(val, v_heur=val.v_exact)
            elif action == "foreign":
                residual = s._vals[slots["result"]].omega_open
                assert residual and not residual.issubset(val.omega_open)
                val = replace(val, omega_open=val.omega_open.union(residual))
            else:
                val = replace(val, v_exact=val.v_exact.union(s._vals[slots["source"]].v_exact))
            s._vals[slot] = val
        elif change == "wrong_origin":
            (token,) = s._vals[slots["allocation"]].v_exact
            s._constructed_instances.pop(token)
        elif change == "no_edge":
            s._out_edges[slots["binding"]] = []
        elif change == "suspended":
            s._suspended_coarse_edges[slots["callee"]] = []
        elif change == "missing_route":
            (site,) = (site for site, name in gate.table.ev.exact if name == "entry.run")
            s._calls_by_stmt.pop(site)

    out = run(tmp_path, change=contaminate, conditional=True)
    result = publication.current(out.pt_solver)
    assert not result.certificates
    (e,) = (e for e in result.proof if e.operation == "instance_call")
    assert not e.exact and e.receiver.ident is None
    assert e.proof.anchor is None and e.proof.allocation is None
    assert dict(result.metrics)["callable_downgraded"] == 1
    assert (*PAIR, 2) not in exact(out.pt_solver.call_edges())
    if change in {"foreign_callee", "foreign_alias", "foreign_binding"}:
        assert dict(result.metrics)["callable_unmatched_omega"] == 1
    if change in {"mixed_alias", "mixed_callee", "second_alias"}:
        assert dict(result.metrics)["callable_mixed"] == 1


@pytest.mark.parametrize(
    "dependency",
    [
        "alias",
        "binding",
        "method",
        "caller",
        "source",
        "argument",
        "factory",
        "allocation",
        "callee",
        "origin_edge",
        "host_edge",
        "initializer_edge",
        "budget",
        "epoch",
        "revision",
        "host_scope",
        "external",
    ],
)
def test_receipt_revocation(tmp_path, dependency):
    out = run(tmp_path, core=INIT if dependency == "initializer_edge" else CORE)
    s = out.pt_solver
    proof = certificate(out)
    event = proof.event
    assert (*PAIR, 2) in both(out)
    host, _, start = next(frame for frame in proof.frames if frame[0] == event.host)
    if dependency == "origin_edge":
        s._calls_by_stmt.pop(event.proof.allocation)
    elif dependency == "host_edge":
        s._calls_by_stmt.pop(start)
    elif dependency == "initializer_edge":
        site = event.proof.allocation
        s._calls_by_stmt[site] = tuple(
            e for e in s._calls_by_stmt[site] if not e.callee_qualname.endswith(".__init__")
        )
        assert any(e.callee_qualname == "core.Convert" for e in s._calls_by_stmt[site])
    elif dependency == "budget":
        s._budget_exhausted = True
    elif dependency == "epoch":
        s.contracts.call_witnesses = replace(
            publication.current(s),
            certificates=(
                replace(proof, fingerprint=replace(proof.fingerprint, tamper_epoch=-1)),
            ),
        )
    elif dependency == "revision":
        s._publication = None
    elif dependency == "host_scope":
        s._scopes[host] = replace(s._scopes[host])
    elif dependency == "external":
        s._frames.external = s._frames.external | {host}
    else:
        slot = _locations(s)[dependency]
        assert slot in dict(proof.inputs)
        s._vals.pop(slot)
    assert not tuple(s.contracts.supported_calls(s))
    assert (*PAIR, 2) not in exact(s.call_edges())


@pytest.mark.parametrize(
    "entry,external",
    [
        (APP.rsplit("run()", 1)[0], False),
        (
            APP.replace("run(): return convert(7)", "run(n): return convert(n)").replace(
                "\nrun()", "\nrun(7)"
            ),
            False,
        ),
        (METHOD, True),
    ],
)
def test_unproven_hosts_remain_conditional(tmp_path, entry, external):
    out = run(tmp_path, entry=entry, conditional=True, external=external)
    s = out.pt_solver
    result = publication.current(s)
    assert not result.certificates
    (evt,) = (e for e in result.proof if e.operation == "instance_call")
    assert evt.proof.anchor is None and evt.proof.allocation is None
    assert evt.receiver.ident is None and not evt.exact
    for edges in (s.call_edges(), CallGraphClient().extract_call_graph(out, current=True)):
        assert any(
            e.callee_qualname.endswith(".__call__") and e.provenance == "HeuristicSeed"
            for e in edges
        )
    assert not tuple(s.contracts.supported_calls(s))
    assert not [
        e
        for e in publication.current(
            run(tmp_path, entry=entry, external=external).pt_solver
        ).proof
        if e.operation == "instance_call"
    ]


@pytest.mark.parametrize(
    "entry,other",
    [
        (APP.replace("return convert(7)", "x=late; return convert(7)") + "late=5\n", ""),
        (APP.replace("return convert(7)", "x=1; x(); return convert(7)"), ""),
        (APP.replace("return convert(7)", "x=1; y=x; y(); return convert(7)"), ""),
        ("def run(): return convert(7)\nrun()\nfrom core import handler as convert\nrun()\n", ""),
        (APP, "import sys\ncache=sys.modules\ncache['core']=other\n"),
        (APP, "import sys\nsys.modules.update(core=other)\n"),
        (APP, "import sys as runtime\nruntime.modules.pop('core')\n"),
        (APP, "from sys import modules as cache\ncache.pop('core')\n"),
        (APP, "from sys import modules as cache\ncache[name]=value\n"),
    ],
)
def test_order_and_escaped_namespace(tmp_path, entry, other):
    s = run(tmp_path, entry=entry, extra={"other": other}, conditional=True).pt_solver
    assert not tuple(s.contracts.supported_calls(s))
    assert (*PAIR, 2) not in exact(s.call_edges())


@pytest.mark.parametrize(
    "other",
    [
        "import sys\nsys.modules['elsewhere']=value\n",
        "import sys\nitem=sys.modules.get('core')\n",
        "from sys import modules as cache\ncache.pop('other',None)\n",
    ],
)
def test_separate_cache_keys(tmp_path, other):
    out = run(tmp_path, extra={"other": other})
    certificate(out)
    metrics = dict(publication.current(out.pt_solver).metrics)
    assert metrics["callable_omega_constructor"] == metrics["callable_omega_import"] == 1
    assert (*PAIR, 2) in both(out)


@pytest.mark.parametrize("body", ["return False and convert(7)", "return 1; convert(7)"])
def test_contradicted_uses_do_not_nominate(tmp_path, body):
    out = run(tmp_path, entry=APP.replace("return convert(7)", body), conditional=True)
    assert not [
        e for e in publication.current(out.pt_solver).proof if e.operation == "instance_call"
    ]


def test_lost_open_ports_do_not_enable_a_certificate(tmp_path):
    def change(gate):
        s = gate.s
        slots = _locations(s)
        for site in ("alias", "callee"):
            v = s._vals[slots[site]]
            s._vals[slots[site]] = replace(v, omega_open=type(v.omega_open)())

    out = run(tmp_path, change=change, conditional=True)
    assert not tuple(out.pt_solver.contracts.supported_calls(out.pt_solver))


@pytest.mark.parametrize("statement", ["assert False", "1/0", "raise ValueError()"])
def test_bound_actors_must_exist(tmp_path, statement):
    entry = METHOD.replace("    def run", f"    def __init__(self): {statement}\n    def run")
    out = run(tmp_path, entry=entry, conditional=True)
    assert not tuple(out.pt_solver.contracts.supported_calls(out.pt_solver))


def test_bound_actor_loses_its_own_initializer(tmp_path):
    entry = METHOD.replace("    def run", "    def __init__(self): self.n=3\n    def run")
    out = run(tmp_path, entry=entry)
    s = out.pt_solver
    proof = certificate(out)
    assert len(proof.frames) == 2
    (site,) = (
        site
        for uid, _, site in proof.frames
        if s._scopes[uid].qualname == "entry.Client.__init__"
    )
    s._calls_by_stmt[site] = tuple(
        e for e in s._calls_by_stmt[site] if not e.callee_qualname.endswith(".__init__")
    )
    assert not tuple(s.contracts.supported_calls(s))


@pytest.mark.parametrize("suite", ["assert False", "y=missing", "def bad(self,x=missing): pass"])
def test_class_must_have_completed(tmp_path, suite):
    out = run(
        tmp_path,
        core=CORE.replace("    def __call__", f"    {suite}\n    def __call__"),
        conditional=True,
    )
    assert not tuple(out.pt_solver.contracts.supported_calls(out.pt_solver))


@pytest.mark.parametrize(
    "source",
    [
        "import sys\nlib=sys\nlib.modules.clear()\n",
        "def bad():\n    import sys\n    sys.modules.clear()\n",
        "import sys\nsetattr(sys,'modules',other)\n",
        "import sys\nsys.meta_path.append(other)\n",
        "import sys\nsys.path_hooks.append(other)\n",
    ],
)
def test_import_cache_mutation(tmp_path, source):
    out = run(tmp_path, extra={"more": source}, conditional=True)
    assert not tuple(out.pt_solver.contracts.supported_calls(out.pt_solver))
