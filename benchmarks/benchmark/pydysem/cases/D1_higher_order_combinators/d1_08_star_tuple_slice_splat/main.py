__all__ = ["entry"]
import workers

def apply_slice(spec):
    idx = slice(1, 3)
    tail = spec[idx]
    return workers.dispatch(*tail)

def entry():
    bundle = ("header_v1", workers.PrimaryWorker(), 13)
    return apply_slice(bundle)
