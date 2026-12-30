__all__ = ["entry"]
import routing

from operator import methodcaller

def call_route(tbl):
    tbl.pop("v1")
    h = tbl.get("v1", routing.FallbackV2Handler())
    return methodcaller("serve")(h)

def entry():
    return call_route(routing.make_table())
