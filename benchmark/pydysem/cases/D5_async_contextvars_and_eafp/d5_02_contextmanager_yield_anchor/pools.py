from contextlib import contextmanager

class PoolConn:
    def ping(self):
        return 200

class ClosedConnDecoy:
    def ping(self):
        return -1

@contextmanager
def acquire_conn():
    conn = PoolConn()
    yield conn

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
