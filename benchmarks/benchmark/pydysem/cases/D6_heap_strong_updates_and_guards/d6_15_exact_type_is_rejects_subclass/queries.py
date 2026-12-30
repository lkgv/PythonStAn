class BaseQuery:
    def fetch_slow_decoy(self):
        return -1

class CachedSubQuery(BaseQuery):
    def fetch_fast(self):
        return 810

class QuerySlot:
    def __init__(self):
        object.__setattr__(self, "_q", CachedSubQuery())

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
