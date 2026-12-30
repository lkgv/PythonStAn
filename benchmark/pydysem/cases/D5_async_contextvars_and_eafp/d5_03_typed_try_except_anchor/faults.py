class TimeoutFault(Exception):
    pass

def handle_timeout_retry():
    return 503

def handle_key_err_decoy():
    return -1

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
GUARD_MASK_4 = 14
GUARD_MASK_5 = 15
