__all__ = ["entry"]
import sandbox

def entry():
    t = sandbox.SecuredTarget()
    return t.exec_safe(23)
