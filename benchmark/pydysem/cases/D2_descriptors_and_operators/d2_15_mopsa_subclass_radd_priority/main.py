__all__ = ["entry"]
import units

import operator

def entry():
    a = units.BaseUnit(12)
    b = units.SubUnit(18)
    return operator.add(a, b)
