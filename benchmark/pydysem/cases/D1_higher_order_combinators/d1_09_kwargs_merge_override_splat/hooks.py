from operator import methodcaller

class OAuthHook:
    def verify(self, uid):
        return uid + 900

class BasicDecoyHook:
    def verify(self, uid):
        return -1

def run_endpoint(hook_cls=BasicDecoyHook, uid=0):
    h = hook_cls()
    return methodcaller("verify", uid)(h)

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
