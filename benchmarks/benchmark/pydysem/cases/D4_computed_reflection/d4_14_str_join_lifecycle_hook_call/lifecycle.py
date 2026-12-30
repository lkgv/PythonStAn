class LifecycleBus:
    def on_worker_ready(self, pid):
        return pid + 1000

    def on_worker_crash_decoy(self, pid):
        return -1

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
GUARD_MASK_4 = 14
GUARD_MASK_5 = 15
GUARD_MASK_6 = 16
GUARD_MASK_7 = 17
