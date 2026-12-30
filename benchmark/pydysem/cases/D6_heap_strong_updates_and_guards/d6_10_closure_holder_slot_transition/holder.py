class IdleBootDecoy:
    def process(self, x):
        return -1

class ArmedWorker:
    def process(self, x):
        return x * 6

class StateHolder:
    def __init__(self):
        object.__setattr__(self, "_w", IdleBootDecoy())

    def arm(self):
        object.__setattr__(self, "_w", ArmedWorker())

def bind_fire(h):
    def fire_closure(x):
        return object.__getattribute__(h, "_w").process(x)
    return fire_closure
