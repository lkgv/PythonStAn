class RedisDrv:
    def get_key(self):
        return 6379

class MemcacheDrv:
    def get_key(self):
        return 6379

class BrokenFileDecoy:
    def get_key(self):
        return -1

DISPATCH_EPOCH = 2026
