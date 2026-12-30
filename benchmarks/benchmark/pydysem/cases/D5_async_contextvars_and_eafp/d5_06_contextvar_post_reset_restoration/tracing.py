from contextvars import ContextVar

class RootTracer:
    def emit_span(self, ms):
        return ms + 100

class TempWindowDecoy:
    def emit_span(self, ms):
        return -1

TRACER = ContextVar("tracer")
TRACER.set(RootTracer())

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
