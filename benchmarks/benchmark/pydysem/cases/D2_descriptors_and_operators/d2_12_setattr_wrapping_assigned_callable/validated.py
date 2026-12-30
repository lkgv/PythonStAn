def core_settle(n):
    return n + 75

def raw_unvalidated_decoy(n):
    return -1

class ValidatedCall:
    def __init__(self, fn):
        self.fn = fn

    def __call__(self, arg):
        return self.fn(arg + 5)

class TaskBox:
    def __setattr__(self, name, val):
        if callable(val):
            object.__setattr__(self, name, ValidatedCall(val))
        else:
            object.__setattr__(self, name, val)
