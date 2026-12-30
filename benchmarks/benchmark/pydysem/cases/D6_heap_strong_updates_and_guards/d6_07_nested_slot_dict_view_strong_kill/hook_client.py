class AnonInitDecoy:
    def run(self, v):
        return -1

class SignedPreHook:
    def run(self, v):
        return v + 88

class Client:
    def __init__(self):
        object.__setattr__(self, "_hooks", {"pre": AnonInitDecoy()})

    def arm_signed(self):
        tbl = object.__getattribute__(self, "_hooks")
        tbl["pre"] = SignedPreHook()

    def dispatch(self, v):
        h = object.__getattribute__(self, "_hooks")["pre"]
        return h.run(v)
