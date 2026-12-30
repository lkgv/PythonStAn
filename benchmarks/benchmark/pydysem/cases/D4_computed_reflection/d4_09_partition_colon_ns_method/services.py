class LedgerSubSvc:
    def settle_batch(self, count):
        return count * 25

    def void_decoy(self, count):
        return -1

class ServiceRoot:
    def __init__(self):
        self.ledger = LedgerSubSvc()

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
