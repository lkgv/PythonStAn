__all__ = ["entry"]
import policy_restore

def entry():
    sec = policy_restore.SecurityHolder()
    with policy_restore.SandboxContext(sec):
        pass
    return sec.verify()
