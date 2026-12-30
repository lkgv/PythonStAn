class ZstdCodec:
    def encode(self, raw):
        return len(raw) + 80

class GzipDecoyCodec:
    def encode(self, raw):
        return -1

def compress_chunk(codec_cls, buf):
    return codec_cls().encode(buf)

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
