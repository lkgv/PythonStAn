class QuicH3Driver:
    def send_h3(self, n):
        return n + 300

class LegacyH1Decoy:
    def send_h1(self, n):
        return -1

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
