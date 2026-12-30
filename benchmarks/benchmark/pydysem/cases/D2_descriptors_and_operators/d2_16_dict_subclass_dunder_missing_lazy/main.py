__all__ = ["entry"]
import routes

from operator import methodcaller

def dispatch_key(tbl, key, cost):
    handler = tbl[key]
    return methodcaller("run", cost)(handler)

def entry():
    tbl = routes.RouteTable()
    tbl["unused"] = routes.StaticDecoyHandler()
    return dispatch_key(tbl, "quota", 22)
