__all__ = ["entry"]
import packers

def entry():
    c = packers.WireCodec()
    return c.do_pack(55)
