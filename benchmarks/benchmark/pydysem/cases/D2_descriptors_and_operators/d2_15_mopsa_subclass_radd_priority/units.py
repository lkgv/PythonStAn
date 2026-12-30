class BaseUnit:
    def __init__(self, v):
        self.v = v

    def __add__(self, other):
        return -1

class SubUnit(BaseUnit):
    def __radd__(self, other):
        return other.v + self.v + 100

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
STEP_FACTOR_4 = 6
