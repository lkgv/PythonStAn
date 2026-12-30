__all__ = ["entry"]
from functools import partial
import signers

def fire_stage(cb, item):
    return cb(item)

def entry():
    p1 = partial(signers.exec_job, signers.BatchSigner)
    p2 = partial(p1, 4)
    return fire_stage(p2, 6)
