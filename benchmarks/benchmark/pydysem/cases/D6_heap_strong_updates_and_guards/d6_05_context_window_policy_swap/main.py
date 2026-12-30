__all__ = ["entry"]
import policy_win

def entry():
    sec = policy_win.SecurityHolder()
    with policy_win.SandboxContext(sec) as active:
        return active.verify()
