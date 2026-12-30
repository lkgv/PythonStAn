def verified_op(x):
    return x + 64

def inst_dict_decoy_fn(x):
    return -1

class EnforcedDataDesc:
    def __init__(self, fn):
        object.__setattr__(self, "_fn", fn)

    def __get__(self, inst, owner=None):
        return object.__getattribute__(self, "_fn")

    def __set__(self, inst, val):
        pass

class Host:
    action = EnforcedDataDesc(verified_op)

    def __init__(self):
        vars(self)["action"] = inst_dict_decoy_fn
