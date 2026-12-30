"""Normalize unambiguous pilot coordinates through the reconstruction's adapter."""

import ast
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Literal

from benchmark.dypybench.staged_truth import _definitions, iter_staged_truth

from pythonstan.clients_and_eval.call_graph_client import canonical_call_pair
from pythonstan.clients_and_eval.dypybench_runner import _Evidence, adapt_external_baseline_output

ROOT = Path("/mnt/data_big/DyPyBench-main/pythonstan_v2_inputs")
OUT = Path(sys.argv[1]).resolve()
(project,) = iter_staged_truth(ROOT, frozenset({48}))
source = project.source_root / "pickledb.py"
native_text = next(
    line.removeprefix("PO_TO_RESULT=")
    for line in (OUT / "stdout.txt").read_text().splitlines()
    if line.startswith("PO_TO_RESULT=")
)
native = json.loads(native_text)
(OUT / "native_result.json").write_text(json.dumps(native, indent=2) + "\n")
by_scope: defaultdict[str, set[str]] = defaultdict(set)
defined = {"pickledb"}
for name, node in _definitions(ast.parse(source.read_bytes())):
    defined.add("pickledb." + name)
    if isinstance(node, ast.ClassDef):
        by_scope[node.name + "_class_initializer"].add(name)
    else:
        by_scope[node.name].add(name)
by_scope["module_initializer"].add("<module>")

edges = []
for caller, callees in native["native_call_graph"].items():
    if not caller.startswith("pickledb.py:"):
        continue
    caller = caller.replace("pickledb.py:", "pickledb:", 1)
    for target in callees:
        if target.startswith("pickledb.py:"):
            target = target.replace("pickledb.py:", "pickledb:", 1)
        elif target.startswith("meta_cls,pickledb.py,"):
            target = target.replace("meta_cls,pickledb.py,", "pickledb:", 1)
        else:
            continue
        edges.append(
            {
                "caller_scope": caller,
                "caller_module": "pickledb",
                "callee_qualname": target,
                "callsite_line": 0,
            }
        )

types = []
occupied_nonempty = 0
ambiguous_nonempty = 0
for key, names in native["poto_plus_type_map"].items():
    file, scope, var = ast.literal_eval(key)
    if not names or file.lstrip("/") != "pickledb.py":
        continue
    occupied_nonempty += 1
    candidates = by_scope[scope]
    if len(candidates) != 1:
        ambiguous_nonempty += 1
        continue
    if var == f"{scope}_ret":
        var = "<return>"
    types.append(
        {
            "module": "pickledb",
            "lexical_scope": next(iter(candidates)),
            "var_location": var,
            "inferred_types": names,
        }
    )

result: dict[str, _Evidence] = {}
exports: tuple[tuple[Literal["potocg", "poto_plus"], dict[str, object]], ...] = (
    ("potocg", {"edges": edges}),
    ("poto_plus", {"types": types}),
)
for name, data in exports:
    output = OUT / (name + ".json")
    output.write_text(json.dumps(data, indent=2) + "\n")
    normalized_types, normalized_edges = adapt_external_baseline_output(name, str(output))
    (OUT / (name + ".normalized.json")).write_text(
        json.dumps(
            {
                "types": [asdict(record) for record in normalized_types],
                "edges": [
                    asdict(edge)
                    for edge in sorted(
                        normalized_edges, key=lambda e: (e.caller_scope, e.callee_qualname)
                    )
                ],
            },
            indent=2,
        )
        + "\n"
    )
    result[name] = (normalized_types, normalized_edges)
static = {
    canonical_call_pair(edge.caller_scope, edge.callee_qualname) for edge in result["potocg"][1]
}
truth = {canonical_call_pair(*pair) for pair in project.truth.observed_edges}
library_truth = {(a, b) for a, b in truth if a in defined and b in defined}
summary = {
    "upstream_commit": "c9dab43c90cb6c8a3a5e1afa76e3be2bf9919b91",
    "source_sha256": native["source_sha256"],
    "pilot_entry_point": native["entrypoint"],
    "library_truth_edges": len(library_truth),
    "pilot_matching_library_edges": sorted(static & library_truth),
    "pilot_normalized_edges": len(static),
    "native_edges": sum(map(len, native["native_call_graph"].values())),
    "native_base_poto_slots": native["ptonly_slot_count"],
    "native_poto_plus_slots": len(native["poto_plus_type_map"]),
    "native_nonempty_poto_plus_slots": occupied_nonempty,
    "ambiguous_nonempty_poto_plus_slots": ambiguous_nonempty,
    "adapted_poto_plus_slots": len(result["poto_plus"][0]),
    "runtime_type_truth": 0,
    "scope": "Only library source and one abstract entry point were provided. The archive "
    "covers a wider execution workload; the intersection is descriptive and not "
    "a fair recall comparison with the complete-source runs.",
}
(OUT / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps(summary, indent=2))
