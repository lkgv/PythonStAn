__all__ = ["entry"]
import holder

def entry():
    h = holder.StateHolder()
    cb = holder.bind_fire(h)
    h.arm()
    return cb(11)
