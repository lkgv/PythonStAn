def commit_ledger(x):
    return x + 500

def rollback_decoy(x):
    return -1

class PipeStep:
    def __init__(self, fn):
        object.__setattr__(self, "_fn", fn)

    def __or__(self, other):
        lhs = object.__getattribute__(self, "_fn")
        rhs = object.__getattribute__(other, "_fn")
        return PipeStep(lambda v: rhs(lhs(v)))

    def __call__(self, v):
        fn = object.__getattribute__(self, "_fn")
        return fn(v)
