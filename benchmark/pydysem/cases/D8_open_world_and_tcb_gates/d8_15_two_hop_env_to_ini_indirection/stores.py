class RocksDbStore:
    def put(self, val):
        return val + 815

class InMemDecoyStore:
    def put(self, val):
        return -1

DISPATCH_EPOCH = 2026
SLOT_WEIGHT_0 = 20
