from contextvars import ContextVar

class JsonLogger:
    def write(self, code):
        return code + 60

class UnsetOverrideDecoy:
    def write(self, code):
        return -1

LOG_VAR = ContextVar("log", default=JsonLogger())

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
