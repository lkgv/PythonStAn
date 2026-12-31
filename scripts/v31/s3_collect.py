"""One isolated arm, memoizing repeated client scans after the timed solve only."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from functools import wraps
import json
from pathlib import Path
import sys
from time import process_time_ns
from unittest.mock import patch

from pythonstan.clients_and_eval import three_valued_reachability_client as reach
from scripts.v31 import fp_all_functions, fp_matrix
from scripts.v31.fp_domain import digest
from scripts.v31.s3_design import hashes, manifest, validate_file
from scripts.v31.s3_solve import run


def stamp(out):
    return (out.sym_index.source_revision, out.tamper_indexer.current_epoch(),
            out.pt_solver.settled_publication())


class Facts:
    """Never retain a project, decision, reachability set or proof across solves."""
    def __init__(self):
        self.cache = {}
        self.output = None
        self.extract = reach._extract_project_facts
        self.hit, self.miss, self.cpu = 0, 0, 0

    def read(self, output, eval_only_lib):
        assert self.output is output
        current = stamp(output)
        prior, facts = self.cache.get(eval_only_lib, (None, None))
        if prior and current[2] is not None and prior[2] is current[2] and current[:2] == prior[:2]:
            self.hit += 1
            return facts
        self.miss += 1
        start = process_time_ns()
        result = self.extract(output, eval_only_lib)
        self.cpu += process_time_ns()-start
        self.cache[eval_only_lib] = current, result
        return result


@contextmanager
def post_solve():
    # calculate records cpu_ns before the first call to measure. Only immutable
    # reachability analysis inputs can be reused. Classify each root set afresh.
    original = fp_matrix.measure
    memo = Facts()
    with ExitStack() as stack:
        @wraps(original)
        def measure(raw, out, *args, **kwargs):
            assert raw["cpu_ns"] > 0 and memo.output is None
            memo.output = out
            for space in (reach, fp_all_functions):
                stack.enter_context(patch.object(space, "_extract_project_facts", memo.read))
            return original(raw, out, *args, **kwargs)
        stack.enter_context(patch.object(fp_matrix, "measure", measure))
        yield memo


def collect(base, tag, item):
    if validate_file(base, tag, item):
        print("verified", item, flush=True)
        return
    with post_solve() as memo:
        run(base, tag, *item)
    print("client", item, memo.hit, memo.miss, memo.cpu, flush=True)
    assert validate_file(base, tag, item)


def batch(base, tag, name):
    assert tag.isidentifier()
    plans = manifest()
    prior = json.loads((base / tag / "source.json").read_bytes())
    assert prior == hashes() and digest(plans) == digest(json.loads((base / tag / "matrix.json").read_bytes()))
    if name.endswith(":Scan:200"):
        item = plans[name.replace(":Scan:", ":L:")]
        item = item[0], item[1], "Scan", item[3]
    else:
        item = plans[name]
    collect(base, tag, item)


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or len(sys.argv) != 4:
        raise SystemExit("Use STAGING TAG UID:MODE:LABEL:K with CPython 3.12, assertions enabled")
    batch(Path(sys.argv[1]), sys.argv[2], sys.argv[3])
