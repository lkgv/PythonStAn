def audit_wrap(fn):
    def wrapped(amount):
        fee = 5
        return fn(amount) + fee
    return wrapped

def raw_decoy_order(amount):
    return -amount

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
STEP_FACTOR_4 = 6
