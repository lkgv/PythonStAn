class UuidCodec:
    @classmethod
    def deserialize(cls, raw):
        return len(raw) + 810

class RawBytesDecoy:
    @classmethod
    def deserialize(cls, raw):
        return -1

DISPATCH_EPOCH = 2026
