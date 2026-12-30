__all__ = ["entry"]
from functools import partial
import ops

def apply_opts(fn, opts):
    return fn(**opts)

def entry():
    step = partial(ops.bind_encoder, ops.FastEncoder, 3)
    cfg = {"payload": 7}
    return apply_opts(step, cfg)
