from contextvars import ContextVar

class MtlsVerifier:
    def verify(self, code):
        return code + 400

class DefaultAnonDecoy:
    def verify(self, code):
        return -1

VERIFIER = ContextVar("verifier", default=DefaultAnonDecoy())
