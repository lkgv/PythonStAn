class BaseFrame:
    @staticmethod
    def digest(n):
        return -1

    def verify(self, n):
        return BaseFrame.digest(n)

class SubFrame(BaseFrame):
    @staticmethod
    def digest(n):
        return n + 95

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
STEP_FACTOR_4 = 6
STEP_FACTOR_5 = 7
STEP_FACTOR_6 = 8
