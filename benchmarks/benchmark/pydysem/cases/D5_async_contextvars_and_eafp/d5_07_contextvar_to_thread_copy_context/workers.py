from contextvars import ContextVar

SIGNER = ContextVar("s")

class EdSigner:
    def sign(self, x):
        return x + 90

class NullDecoySigner:
    def sign(self, x):
        return -1

SIGNER.set(NullDecoySigner())

def work(n):
    return SIGNER.get().sign(n)
