class FastEncoder:
    def commit(self, n):
        return n + 10

class SlowDecoyEncoder:
    def commit(self, n):
        return -1

def bind_encoder(codec_cls, scale, payload=0):
    enc = codec_cls()
    return enc.commit(scale * payload)

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
