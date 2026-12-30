class TargetHost:
    pass

def commit_shard_tx(tx_id):
    return tx_id + 500

def abort_shard_decoy(tx_id):
    return -1

def install_op(host, code, fn):
    vars(host)["op_" + code] = fn

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
GUARD_MASK_4 = 14
GUARD_MASK_5 = 15
