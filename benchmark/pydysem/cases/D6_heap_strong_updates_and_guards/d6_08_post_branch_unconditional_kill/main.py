__all__ = ["entry"]
import runners

def entry():
    r = runners.Runner(True)
    r.upgrade_final()
    return r.exec_final(20)
