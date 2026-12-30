__all__ = ["entry"]
import sinks

def entry():
    cls = sinks.build_sink_cls()
    inst = cls()
    return inst.flush(9)
