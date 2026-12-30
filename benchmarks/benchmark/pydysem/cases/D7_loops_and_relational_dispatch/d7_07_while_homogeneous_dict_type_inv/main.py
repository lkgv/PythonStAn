__all__ = ["entry"]
import counters

def summarize(tbl):
    item = tbl["a"]
    if isinstance(item, counters.IntCounter):
        return item.digest()
    return counters.StrFallbackDecoy().abort()

def entry():
    return summarize(counters.populate())
