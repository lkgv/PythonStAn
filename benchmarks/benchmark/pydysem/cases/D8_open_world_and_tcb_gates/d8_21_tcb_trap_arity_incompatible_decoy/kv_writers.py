class AuditWriter:
    def write_kv(self, k, v):
        return len(k) + v

class BrokenZeroArgDecoy:
    def write_kv(self):
        return -1

DISPATCH_EPOCH = 2026
