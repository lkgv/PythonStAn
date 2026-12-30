from contextvars import ContextVar

class ConfiguredJwtValidator:
    def verify(self):
        return 819

class FallbackAnonDecoy:
    def verify(self):
        return -1

TENANT_VAR = ContextVar("tenant")
