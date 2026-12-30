__all__ = ["entry"]
from operator import methodcaller
import pruning

class PreflightBox:
    def run(self):
        return pruning.active_preflight_check()

def dead_tail():
    raise pruning.ExpectedStop("halt")
    return pruning.post_raise_dead_decoy()

def entry():
    _ = pruning.lazy_stream()
    try:
        dead_tail()
    except pruning.ExpectedStop:
        pass
    return methodcaller("run")(PreflightBox())
