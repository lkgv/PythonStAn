class SteadyProcessor:
    def handle(self, x):
        return x + 500

class WarmupDecoyProcessor:
    def handle(self, x):
        return -1

def build_switcher():
    active_cls = WarmupDecoyProcessor
    def arm_steady():
        nonlocal active_cls
        active_cls = SteadyProcessor
    def runner(v):
        from operator import methodcaller
        inst = active_cls()
        return methodcaller("handle", v)(inst)
    return arm_steady, runner

SUITE_EPOCH = 2026
