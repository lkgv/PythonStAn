class FrameDecoder:
    def op_ping_handler(self, seq):
        return seq + 64

    def op_kill_decoy(self, seq):
        return -1

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
GUARD_MASK_4 = 14
GUARD_MASK_5 = 15
GUARD_MASK_6 = 16
