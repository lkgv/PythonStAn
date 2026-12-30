__all__ = ["entry"]
import dsl

def entry():
    ep = dsl.RouterRoot("api") / "v2" / dsl.Endpoint(dsl.serve_orders_v2)
    return ep.invoke()
