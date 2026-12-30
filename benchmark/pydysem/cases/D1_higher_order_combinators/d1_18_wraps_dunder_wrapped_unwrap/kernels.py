from functools import wraps

def locked_wrapper_decoy(x):
    return -1

def guard_lock(fn):
    @wraps(fn)
    def locked(x):
        return locked_wrapper_decoy(x)
    return locked

@guard_lock
def raw_fast_kernel(x):
    return x * 9

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
