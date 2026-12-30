class BatchSigner:
    def sign(self, val):
        return val + 44

class NullDecoySigner:
    def sign(self, val):
        return -1

def exec_job(signer_cls, scale, token):
    inst = signer_cls()
    return inst.sign(scale * token)

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
