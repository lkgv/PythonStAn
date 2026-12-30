class BaseSink:
    pass

def fast_flush(self, count):
    return count * 8

def slow_flush_decoy(self, count):
    return -1

def build_sink_cls():
    return type("FastSink", (BaseSink,), {"flush": fast_flush})

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
STEP_FACTOR_4 = 6
STEP_FACTOR_5 = 7
