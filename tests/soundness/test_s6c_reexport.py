"""Re-exports must be explicit and cannot turn a shadow into a standard descriptor."""
import pytest

from tests.soundness.test_initialized_member import ask, observed
from tests.soundness.test_property_call import run
from tests.soundness.test_s6c_positive import FACTORY, only


@pytest.mark.parametrize("module", ["functools", "werkzeug.utils", "kombu.utils"])
def test_explicit_cached_import_chain(tmp_path, module):
    (tmp_path / "impl.py").write_text(f"from {module} import cached_property as memo\n")
    (tmp_path / "api.py").write_text("from impl import memo as cached_property\n")
    code = FACTORY.replace("from functools", "from api")
    out, cid = only(code, tmp_path)
    assert out.pt_solver.contracts.owned[cid].write.open_dispatch


@pytest.mark.parametrize("module", [
    "from functools import cached_property\ncached_property = another",
    "from functools import *",
    "from unknown import cached_property",
    "from api import cached_property",
    "from functools import cached_property\nfrom others import *",
    "from functools import cached_property\ndef __getattr__(name): return opaque",
])
def test_import_chain_can_be_vetoed(tmp_path, module):
    (tmp_path / "api.py").write_text(module + "\n")
    code = FACTORY.replace("from functools", "from api")
    assert not observed(run(tmp_path, code, False, ask(code)))
