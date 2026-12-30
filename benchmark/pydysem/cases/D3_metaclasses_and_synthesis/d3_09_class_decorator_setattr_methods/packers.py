def msgpack_pack_impl(self, v):
    return v + 45

def xml_pack_decoy(self, v):
    return -1

IMPLS = {"pack": msgpack_pack_impl, "xml": xml_pack_decoy}

def attach_ops(cls):
    for op_name in cls._OPS:
        setattr(cls, "do_" + op_name, IMPLS[op_name])
    return cls

@attach_ops
class WireCodec:
    _OPS = ("pack",)

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
