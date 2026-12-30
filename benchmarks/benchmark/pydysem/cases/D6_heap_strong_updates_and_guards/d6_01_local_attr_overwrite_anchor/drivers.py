class StubDecoyDriver:
    def send(self, x):
        return -1

class LiveDriver:
    def send(self, x):
        return x + 100

class Conn:
    def __init__(self):
        self.driver = StubDecoyDriver()

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
GUARD_MASK_4 = 14
GUARD_MASK_5 = 15
