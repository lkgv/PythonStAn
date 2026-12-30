class EventHost:
    pass

class MetricsPlugin:
    def __init__(self, base):
        self.base = base

    def on_finish(self, count):
        return self.base + count

class DisabledDecoyPlugin:
    def on_finish(self, count):
        return -1

PROTOCOL_REV = 311
