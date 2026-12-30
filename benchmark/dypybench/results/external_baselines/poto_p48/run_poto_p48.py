"""Drive the unmodified ECOOP PoTo artifact from the pickledb library source."""

import base64
import hashlib
import json
import pickle
import resource
import sys
from pathlib import Path
from time import perf_counter
from types import CodeType
from typing import cast

sys.path.insert(0, "/poto")

import infer  # type: ignore[import-not-found]
import infer_shallow_type  # type: ignore[import-not-found]
import poto  # type: ignore[import-not-found]

root = Path("/input")
path = root / "pickledb.py"
scratch = "/scratch/"
evaluation_counts = {"dynamic_exec": 0, "guarded_file_exec": 0}


def audit(event: str, args: tuple[object, ...]) -> None:
    if event != "exec":
        return
    code = cast(CodeType, args[0])
    if code.co_filename.startswith("/input/"):
        evaluation_counts["guarded_file_exec"] += 1
        raise RuntimeError("Cannot execute staged source file")
    if code.co_filename == "<string>":
        evaluation_counts["dynamic_exec"] += 1


sys.addaudithook(audit)
started = perf_counter()
poto.run_one(str(root) + "/", "pickledb", str(root) + "/", "load", str(path), scratch)
worklist_finished = perf_counter()
native = Path(scratch) / "poto_result/pickledb"
cg_file = next((native / "cg_nodes_v2").glob("*.pkl"))
points_to_file = next(native.glob("*.pkl"))
poto.merge_result_without_tests_file("pickledb", scratch)
infer.print_PT_in_this_format("pickledb", scratch)
plain = Path(scratch) / "poto_result/PTonly_pickledb.txt"
types: dict[str, list[str]] = {}
infer.collect_pt_map("pickledb", scratch, types)
initial_type_slots = len(types)
infer_shallow_type.infer(str(root) + "/", "pickledb", types)
elapsed = perf_counter() - started

print(
    "PO_TO_RESULT="
    + json.dumps(
        {
            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "python_version": sys.version,
            "entrypoint": "pickledb.load",
            "wall_sec": elapsed,
            "worklist_sec": worklist_finished - started,
            "peak_rss_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
            "audit_counts": evaluation_counts,
            "native_call_graph": pickle.loads(cg_file.read_bytes()),
            "native_cg_pickle_b64": base64.b64encode(cg_file.read_bytes()).decode(),
            "native_pt_pickle_b64": base64.b64encode(points_to_file.read_bytes()).decode(),
            "native_ptonly_txt": plain.read_text(),
            "ptonly_slot_count": initial_type_slots,
            "poto_plus_type_map": types,
        },
        sort_keys=True,
    )
)
