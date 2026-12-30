__all__ = ["entry"]
import resolvers

def entry():
    r = resolvers.QueryEntry(True)
    return r.resolve(20)
