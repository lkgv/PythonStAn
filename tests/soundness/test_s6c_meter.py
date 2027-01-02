"""The work meter observes the same validation calls and final open slots."""
import json
from hashlib import sha256

import pytest

from scripts.s3.sprint_telemetry import capture
from scripts.v31 import s3_solve
from scripts.v31.s3_project import dispatch
from tests.soundness.test_initialized_member import CACHED
from tests.soundness.test_s6c_positive import only
from tests.soundness.test_s6c_routes import DISPATCH, FACTORY


@pytest.mark.parametrize("source,transitive", [(CACHED, False), (DISPATCH, True), (FACTORY, True)])
def test_on_path_accounting(tmp_path, source, transitive, monkeypatch):
    path = tmp_path / "test.json"
    receipt = tmp_path / "s6c_search/sample.json"
    monkeypatch.setattr(s3_solve, "measure", lambda out, edges: dict(sites=dispatch(out.pt_solver)))
    with capture(tmp_path, "sample", path):
        out, cid = only(source, tmp_path)
        data = s3_solve.measure(out, [])
        path.write_text(json.dumps(data))
    record = json.loads(receipt.read_text())
    assert record["file"] == sha256(path.read_bytes()).hexdigest()
    site = out.pt_solver.contracts.owned[cid].write.uses[0].site
    layers = {evt[0] for evt in record["events"] if evt[1] == site}
    assert layers == {"stage1", "directed"} and min(record["cpu_ns"].values()) > 0
    assert all("@" in reason and "_v31." in reason for _, _, verdict, reason, _ in record["events"]
               if verdict == "refused")
    (stmt, family, receiver, target, inputs, entry, depth), = record["positive"]
    assert stmt == site and family.startswith("Requested") and receiver and target and inputs
    assert isinstance(entry, bool) and (depth > 0) is transitive
