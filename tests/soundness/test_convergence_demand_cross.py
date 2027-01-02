"""Cross-check the opt-in proof against existing native branches and expiry."""

from __future__ import annotations

from collections import Counter

import pytest
from tests.soundness.test_convergence_demand_v31 import (
    BASE,
    CALL,
    CALLER,
    HOST,
    SOURCE,
    TARGET,
    assert_event,
    index,
    records,
    solve,
)
from tests.soundness.test_initialized_member import CACHED
from tests.soundness.test_registry_dispatch_v31 import APP, CORE, GOOD
from tests.soundness.test_verified_dispatch import report

from pythonstan.tcb_core import ir_nodes as ir
from pythonstan.tcb_core.gates import (
    demand_entry_v31 as entries,
    demand_packing_v31 as packing,
    demand_sites_v31 as sites,
    witness_publication_v31 as publication,
)
from pythonstan.tcb_core.gates.recent_object_v31 import Refused
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import ProductLatticeVal as Value

FACTORY = """class Part:
    def __init__(self, parent):
        self.parent = parent
    def act(self): return self.parent
class Maker:
    def create(self):
        return Part(self)

maker = Maker()
part = maker.create()
part.act()
"""
PHYSICAL = CACHED.replace("return self._part", "temp = self._part\n        return temp")


def test_registry_proofs_retain_their_own_origin(tmp_path):
    out = solve(tmp_path, APP, {"core.py": CORE}, decorated_seeds=True)
    s = out.pt_solver
    proof = publication.current(s).proof
    targets = {s._scopes[r.target].qualname for r in proof if r.operation == "registry" and r.exact}
    assert targets == GOOD and not records(out)
    raw, client, _ = report(out)
    assert {target for host, target, _ in raw & client if host == "core.dispatch"} >= GOOD


def test_existing_factory_does_not_gain_a_duplicate_heap_context(tmp_path):
    out = solve(tmp_path, FACTORY)
    s = out.pt_solver
    assert s.contracts.counters["direct_derived"] > 0
    assert not [o for o in s.contracts.owned.values() if o.write.family.startswith("Scoped")]
    raw, client, _ = report(out)
    assert ("app.Maker.create", "app.Part", 7) in raw & client
    assert ("app", "app.Part.act", 11) in raw & client
    assert not records(out)


def test_ordinary_physical_proof_precedes_super_fallback(tmp_path):
    out = solve(tmp_path, PHYSICAL, enumerate_property_calls=True)
    s = out.pt_solver
    (owner,) = s.contracts.owned.values()
    assert owner.write.family == "EnumeratedPhysicalCachedInvocation"
    assert not s.contracts.counters.get("demand_property_attempt")
    raw, client, _ = report(out)
    assert any(c == "app.Cabinet.listen" and t == "app.Speaker.tune" for c, t, _ in raw & client)


@pytest.mark.parametrize("before", [False, True])
def test_an_unresolved_earlier_pack_cannot_supply_or_mask_a_real_one(tmp_path, before):
    unknown = "proxy.relay(*unknown)"
    src = SOURCE.replace(CALL, "\n".join((unknown, CALL) if before else (CALL, unknown)))
    out = solve(tmp_path, src)
    event = assert_event(out, src)
    (actual,) = [
        st for st in out.pt_solver._scopes[0].stmts if isinstance(st, ir.IRCallStmt) and st.kw_args
    ]
    assert [p.site for p in event.proof.path if p.operation == "activation"] == [actual.stmt_id]


@pytest.mark.parametrize("where", ["receiver", "allocation", "method", "callee", "self", "pack"])
def test_foreign_port_cannot_justify_the_same_receiver_after_resolve(tmp_path, where):
    out = solve(tmp_path)
    ctx = index(out, SOURCE)
    s = ctx.s
    fn = ctx.signed(CALLER)
    host = ctx.module["app"]
    (route,) = entries.Entries(ctx, Counter()).paths(fn)
    call = route.activation.ingress
    op = ctx.single(host, call.func_var)
    allocation = ctx.single(host, op.base_var)
    target = {
        "receiver": sites.variable(ctx, host, op.base_var),
        "allocation": ctx.anchor(allocation),
        "method": ctx.anchor(op),
        "callee": ctx.slots._slot_map[ids.make_call_target_slot_desc(call.stmt_id)],
        "self": sites.variable(ctx, fn, "self"),
        "pack": sites.variable(ctx, fn, "args"),
    }[where]
    current = packing.current(ctx, fn, "self", route.activation, route.watch)
    assert current.value.v_exact
    foreign = s._intern.intern_port(
        ids.OpenBoundaryPort(ids.OpenPortKind.EXTERNAL_MUT, call.stmt_id)
    )
    s.add_base_fact(target, Value.from_open_port(foreign))
    s.solve_to_fixpoint()
    assert publication.current(s) is None
    with pytest.raises(Refused):
        packing.current(ctx, fn, "self", route.activation, {})
    ctx = index(out, SOURCE)
    after = list(entries.Entries(ctx, Counter()).paths(fn))
    if where == "pack":
        (route,) = after
        terminal = next(st for st in fn.stmts if isinstance(st, ir.IRCallStmt) and st.kw_args)
        receiver = packing.current(ctx, fn, "self", route.activation, route.watch)
        with pytest.raises(Refused):
            packing.bind(
                ctx, fn, terminal, ctx.signed(TARGET), receiver, route.watch, route.activation
            )
    else:
        assert not after


@pytest.mark.parametrize("inside", ["Proxy().relay(3, key=False)", "p.relay(3, key=False)"])
def test_nested_invocation_reaches_the_original_module_call(tmp_path, inside):
    root = "launch(Proxy())" if inside.startswith("p.") else "launch()"
    prefix = BASE + HOST[: HOST.index("proxy = ")]
    param = "p" if inside.startswith("p.") else ""
    src = prefix + f"def launch({param}):\n    {inside}\n{root}\n"
    out = solve(tmp_path, src, split_provenance=False)
    event = assert_event(out, src)
    assert [p.symbol for p in event.proof.path if p.operation == "activation"] == [
        "app",
        "app.launch",
    ]
    assert not records(solve(tmp_path, src.replace(root + "\n", ""), split_provenance=False))


@pytest.mark.parametrize(
    "extra",
    [
        "class Bad:\n    def __init__(self, needed): pass\n",
        "class Bad:\n    def __init__(self): raise ValueError()\n",
        "class Bad:\n    def __init__(self): return 1\n",
    ],
)
def test_invalid_constructor_argument_cannot_become_a_pack_element(tmp_path, extra):
    src = SOURCE.replace("class Proxy", extra + "class Proxy").replace(
        "proxy.relay(3", "proxy.relay(Bad()"
    )
    assert not records(solve(tmp_path, src))
