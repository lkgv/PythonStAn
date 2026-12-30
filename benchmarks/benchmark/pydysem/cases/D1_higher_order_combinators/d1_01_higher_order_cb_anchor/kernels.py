def fast_hash(val):
    base = val * 31
    return base + 7

def slow_hash_decoy(val):
    return val - 999

def run_once(cb, item):
    scaled = item + 2
    return cb(scaled)

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
