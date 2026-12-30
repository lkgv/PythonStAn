"""Count invocation-scoped precision separately from unconditional type closure."""

from collections import Counter

from scripts.v31.native import canonical, is_test
from scripts.v31.native_report import fingerprint

from pythonstan.clients_and_eval.entry_context_v31 import entry_contexts
from pythonstan.clients_and_eval.type_inference_client import format_atom_runtime_type
from pythonstan.tcb_core.lattice.intern_table import AtomId
from pythonstan.tcb_core.lattice.product_lattice import lattice_leq


def slot(v):
    return dict(exact=list(v.v_exact), hints=list(v.v_heur), ports=list(v.omega_open))


def state(out, v):
    return {
        "digest": fingerprint(slot(v)),
        "exact": len(v.v_exact),
        "hints": len(v.v_heur),
        "ports": len(v.omega_open),
        "closed": v.is_closed_exact(),
        "types": sorted(
            {format_atom_runtime_type(out.intern.get_atom(AtomId(i))) for i in v.all_known_atoms()}
        ),
    }


def rows(out):
    before = out.pt_solver.settled_publication()
    views = entry_contexts(out)
    items = []
    for view in views:
        broad, precise = dict(view.baseline), dict(view.pure)
        if view.closed_sites:
            assert broad.keys() == precise.keys()
        for name, value in precise.items():
            assert value.v_exact and not value.v_heur and not value.omega_open
            assert lattice_leq(value, broad[name], out.intern)
        for route in (*view.closed_sites, *view.other_sites):
            chosen, opened = view.inputs(route.caller, route.statement)
            assert opened == (route.reason != "pure")
            assert chosen == (view.baseline if opened else view.pure)
        items.append(
            dict(
                body=view.body,
                incomplete=view.incomplete_callers,
                routes=[
                    (r.caller, r.statement, r.reason)
                    for r in (*view.closed_sites, *view.other_sites)
                ],
                baseline={k: state(out, v) for k, v in broad.items()},
                pure={k: state(out, v) for k, v in precise.items()},
            )
        )
    assert out.pt_solver.settled_publication() is before
    return items


def item_counts(item, routes):
    admitted = sum(why == "pure" for _, _, why in routes)
    mixed = int(0 < admitted < len(routes))
    live = int(admitted > 0)
    base, focused = item["baseline"], item["pure"]
    restored = sum(not base[k]["closed"] for k in focused) * live
    fewer = sum(len(v["types"]) < len(base[k]["types"]) for k, v in focused.items()) * live
    return dict(
        bodies=1,
        sites=len(routes),
        pure_sites=admitted,
        pure_bodies=live,
        mixed_bodies=mixed,
        pure_formals=len(focused) * live,
        closed_from_open=restored,
        mixed_closed_from_open=mixed * restored,
        closed_from_port=sum(bool(base[k]["ports"]) for k in focused) * live,
        narrower_types=fewer,
        incomplete_bodies=int(item["incomplete"]),
        guarded_bindings=admitted * len(focused),
        guarded_from_open=admitted * restored,
    )


def count(table, view):
    def include(scope):
        return view == "All" or not is_test(canonical(scope))

    totals = Counter()
    reasons = Counter()
    for item in table:
        routes = [row for row in item["routes"] if include(row[0])]
        if routes and include(item["body"]):
            totals.update(item_counts(item, routes))
            reasons.update(r[2] for r in routes)
    return dict(totals), dict(reasons)


def summarize(out):
    table = rows(out)
    return {
        "fingerprint": fingerprint(table),
        "table": table,
        "counts": {view: count(table, view) for view in ("Production", "All")},
    }
