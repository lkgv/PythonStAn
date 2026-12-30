def dead_bypass_decoy(x):
    return -1

def instrument(cls):
    orig = cls.execute
    def wrapped(self, x):
        return orig(self, x) + 10
    cls.execute = wrapped
    return cls

@instrument
class JobTask:
    def execute(self, x):
        return x * 3

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
