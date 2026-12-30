class CompiledResolver:
    def resolve(self, n):
        return n + 80

class RawUncompiledDecoy:
    def resolve(self, n):
        return -1

class DispatchMeta(type):
    def __call__(cls, fast=True):
        if fast:
            return CompiledResolver()
        return RawUncompiledDecoy()

class QueryEntry(metaclass=DispatchMeta):
    pass

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
