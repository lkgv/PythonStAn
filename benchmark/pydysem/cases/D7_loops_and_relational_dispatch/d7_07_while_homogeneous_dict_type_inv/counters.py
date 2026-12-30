class IntCounter:
    def digest(self):
        return 420

class StrFallbackDecoy:
    def abort(self):
        return -1

def populate():
    keys = ("a", "b")
    vals = (IntCounter(), IntCounter())
    tbl = {}
    idx = 0
    while idx < len(keys):
        tbl[keys[idx]] = vals[idx]
        idx += 1
    return tbl
