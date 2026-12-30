class TraceSink:
    def record(self, val):
        return val + 33

class DropDecoySink:
    def record(self, val):
        return -1

def with_sink(sink_cls):
    def dec(fn):
        def inner(*args, **kwargs):
            return fn(sink_cls(), *args, **kwargs)
        return inner
    return dec

def add_offset(delta):
    def dec(fn):
        def outer(*args, **kwargs):
            return fn(*args, **kwargs) + delta
        return outer
    return dec
