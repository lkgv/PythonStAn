__all__ = ["entry"]
import nondata

def entry():
    ctrl = nondata.Controller()
    return ctrl.hook(18)
