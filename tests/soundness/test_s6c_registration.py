"""A verified ABC decorator may register a class but may not replace it."""
import pytest
from tests.soundness.test_initialized_member import CACHED, ask, observed
from tests.soundness.test_property_call import run
from tests.soundness.test_s6c_positive import only


@pytest.mark.parametrize("header,decl", [
    ("from vine import Thenable", "Thenable"),
    ("from vine.abstract import Thenable as Interface", "Interface"),
    ("import collections.abc as abc", "abc.MutableMapping"),
    ("from collections.abc import Callable", "Callable"),
])
def test_identity_class_registration(tmp_path, header, decl):
    code = header + "\n" + CACHED.replace("class Speaker:", f"@{decl}.register\nclass Speaker:")
    s, cert = only(code, tmp_path)
    assert s.pt_solver.contracts.owned[cert].write.open_dispatch


@pytest.mark.parametrize("header", [
    "from external import Thenable",
    "from vine import Thenable\nThenable = replacement",
    "from vine import Thenable\nThenable.register = other",
    "from vine import Thenable\nsetattr(Thenable, 'register', other)",
    "from collections.abc import Other as Thenable",
    "class Thenable:\n    def register(cls): return replacement",
])
def test_registration_requires_a_specific_noninterfering_api(tmp_path, header):
    code = header + "\n" + CACHED.replace("class Speaker:", "@Thenable.register\nclass Speaker:")
    assert not observed(run(tmp_path, code, False, ask(code)))
