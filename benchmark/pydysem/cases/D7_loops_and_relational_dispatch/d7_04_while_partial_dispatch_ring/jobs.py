from functools import partial

def hi(weight, item):
    return weight * item

def low_decoy(weight, item):
    return -1

def build():
    specs = [("HIGH", hi, 10), ("LOW", low_decoy, 1)]
    ring = {}
    i = 0
    while i < len(specs):
        tier, fn, w = specs[i]
        ring[tier.lower()] = partial(fn, w)
        i += 1
    return ring
