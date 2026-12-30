class LegacyDecoyVerifier:
    def verify(self, tok):
        return -1

class OAuthVerifier:
    def verify(self, tok):
        return len(tok) + 90

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
GUARD_MASK_4 = 14
GUARD_MASK_5 = 15
GUARD_MASK_6 = 16
GUARD_MASK_7 = 17
GUARD_MASK_8 = 18
GUARD_MASK_9 = 19
