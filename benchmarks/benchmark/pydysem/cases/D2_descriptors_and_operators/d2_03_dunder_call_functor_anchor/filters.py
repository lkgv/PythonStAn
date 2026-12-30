class GainFilter:
    def __init__(self, factor):
        self.factor = factor

    def __call__(self, sample):
        return sample * self.factor

class NoopFilterDecoy:
    def __call__(self, sample):
        return -1

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
STEP_FACTOR_4 = 6
STEP_FACTOR_5 = 7
STEP_FACTOR_6 = 8
STEP_FACTOR_7 = 9
