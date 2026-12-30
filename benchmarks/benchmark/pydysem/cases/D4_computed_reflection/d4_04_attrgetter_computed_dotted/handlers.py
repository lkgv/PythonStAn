class BillingGroup:
    def run_cap(self, cents):
        return cents + 9

    def run_void_decoy(self, cents):
        return -1

class Hub:
    def __init__(self):
        self.bill = BillingGroup()

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
