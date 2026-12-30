__all__ = ["entry"]
from functools import reduce
import onion

def entry():
    base = onion.make_core(onion.CoreLedger)
    stack = reduce(onion.wrap_layer, (3, 7), base)
    return stack(15)
