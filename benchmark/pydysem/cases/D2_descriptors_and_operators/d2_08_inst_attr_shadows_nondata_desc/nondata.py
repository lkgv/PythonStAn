class LiveInstanceHook:
    def fire(self, n):
        return n + 52

class DeadFallbackHook:
    def fire(self, n):
        return -1

class ShadowedNonDataDesc:
    def __get__(self, inst, owner=None):
        return DeadFallbackHook().fire

class Controller:
    hook = ShadowedNonDataDesc()

    def __init__(self):
        object.__setattr__(self, "hook", LiveInstanceHook().fire)

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
