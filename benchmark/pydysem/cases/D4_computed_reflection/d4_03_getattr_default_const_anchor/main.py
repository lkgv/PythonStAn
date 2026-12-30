__all__ = ["entry"]
import fallbacks

def entry():
    obj = fallbacks.EmptyPlugin()
    cb = getattr(obj, "missing_hook", fallbacks.fallback_fn)
    return cb(6)
