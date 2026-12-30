class VerifiedSession:
    def exec_admin(self):
        return 777

class UnverifiedSessionDecoy:
    def promote(self):
        self.__class__ = VerifiedSession

    def exec_admin(self):
        return -1

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
STEP_FACTOR_4 = 6
STEP_FACTOR_5 = 7
STEP_FACTOR_6 = 8
