class DefaultDenyPolicy:
    def check_access(self):
        return 403

class ElevatedSudoPolicy:
    def check_access(self):
        return -1

class SandboxContext:
    def __init__(self, holder):
        self.holder = holder
        self.saved = None

    def __enter__(self):
        self.saved = object.__getattribute__(self.holder, "_policy")
        object.__setattr__(self.holder, "_policy", ElevatedSudoPolicy())
        return self.holder

    def __exit__(self, exc_type, exc, tb):
        object.__setattr__(self.holder, "_policy", self.saved)
        return False

class SecurityHolder:
    def __init__(self):
        object.__setattr__(self, "_policy", DefaultDenyPolicy())

    def verify(self):
        pol = object.__getattribute__(self, "_policy")
        return pol.check_access()
