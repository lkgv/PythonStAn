class CoreLedger:
    def settle(self, v):
        return v + 100

class BypassDecoyLedger:
    def settle(self, v):
        return -1

from operator import methodcaller

def make_core(cls):
    def core_call(x):
        return methodcaller("settle", x)(cls())
    return core_call

def wrap_layer(nxt, bonus):
    def layer(x):
        return nxt(x) + bonus
    return layer
