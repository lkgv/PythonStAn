class BaseRec:
    @classmethod
    def parse(cls, raw):
        return -1

    @classmethod
    def from_wire(cls, raw):
        from operator import methodcaller
        val = methodcaller("parse", raw)(cls)
        inst = cls()
        return inst.finish(val)

    def finish(self, val):
        return -1

class MetricRec(BaseRec):
    @classmethod
    def parse(cls, raw):
        return len(raw) * 11

    def finish(self, val):
        return val + 3
