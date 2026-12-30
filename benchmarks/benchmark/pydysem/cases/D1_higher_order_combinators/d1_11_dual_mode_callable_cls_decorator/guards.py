class ProdHandler:
    def execute(self, v):
        return v * 4

class MockDecoyHandler:
    def execute(self, v):
        return -1

class GuardDec:
    def __init__(self, tier="mock"):
        self.tier = tier

    def __call__(self, fn):
        cls = ProdHandler if self.tier == "prod" else MockDecoyHandler
        box = object.__new__(GuardDec)
        object.__setattr__(box, "_h", cls())
        def runner(x):
            return fn(object.__getattribute__(box, "_h").execute(x))
        return runner
