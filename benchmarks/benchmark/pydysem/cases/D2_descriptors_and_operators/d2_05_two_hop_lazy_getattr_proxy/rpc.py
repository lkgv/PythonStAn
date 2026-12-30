class BillingBackend:
    def settle(self, cents):
        return cents + 5

class AuditDecoyBackend:
    def settle(self, cents):
        return -1

class LazyChannelProxy:
    def __init__(self, factory):
        object.__setattr__(self, "_factory", factory)
        object.__setattr__(self, "_target", None)

    def __getattr__(self, name):
        tgt = object.__getattribute__(self, "_target")
        if tgt is None:
            tgt = object.__getattribute__(self, "_factory")()
            object.__setattr__(self, "_target", tgt)
        return getattr(tgt, name)
