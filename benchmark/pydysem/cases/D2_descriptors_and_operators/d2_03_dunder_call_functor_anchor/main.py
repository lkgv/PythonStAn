__all__ = ["entry"]
import filters

def entry():
    flt = filters.GainFilter(6)
    return flt(11)
