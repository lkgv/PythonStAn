from contextvars import ContextVar

class RootNoopDecoy:
    def record(self):
        return -2

class TierOneSpan:
    def record(self):
        return 301

class TierTwoDecoy:
    def record(self):
        return -1

SPAN_VAR = ContextVar("span", default=RootNoopDecoy())
