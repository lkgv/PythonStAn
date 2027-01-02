"""ABC support does not license direct instantiation of abstract classes."""
import pytest
from tests.soundness.test_initialized_member import CACHED, ask, observed
from tests.soundness.test_property_call import run
from tests.soundness.test_s6c_positive import only

ABC = """from abc import ABCMeta, abstractmethod as duty
class Contract(metaclass=ABCMeta):
    @duty
    def need(self): pass
"""


@pytest.mark.parametrize("base", [
    ABC,
    ABC.replace("from abc", "import abc\nfrom abc").replace("@duty", "@abc.abstractmethod"),
])
def test_instance_proof_requires_concrete_implementation(tmp_path, base):
    code = base + CACHED.replace("class Speaker:", "class Speaker(Contract):")
    assert not observed(run(tmp_path, code, False, ask(code)))
    concrete = code.replace("class Speaker(Contract):", "class Speaker(Contract):\n    def need(self): pass")
    only(concrete, tmp_path)
