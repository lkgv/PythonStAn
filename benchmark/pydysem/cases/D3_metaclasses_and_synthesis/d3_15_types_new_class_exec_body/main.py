__all__ = ["entry"]
import dyn_cls

def entry():
    cls = dyn_cls.REG["live"]
    return cls().run(12)
