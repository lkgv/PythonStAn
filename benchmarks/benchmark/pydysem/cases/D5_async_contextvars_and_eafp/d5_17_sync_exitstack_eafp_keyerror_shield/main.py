__all__ = ["entry"]
from contextlib import ExitStack
import shield

def entry():
    buf = []
    data = {"ok": 1}
    with ExitStack() as stack:
        stack.enter_context(shield.FaultShield(buf, shield.FaultRecorder()))
        _ = data["missing_key"]
    return buf[0]
