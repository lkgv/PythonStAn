class RealTarget:
    def invoke(self, meta):
        return len(meta) + 60

class KwCollisionDecoy:
    def invoke(self, meta):
        return -1

from operator import methodcaller

def call_isolated(target_cls, /, **kw):
    inst = target_cls()
    return methodcaller("invoke", kw)(inst)

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
STEP_FACTOR_4 = 6
