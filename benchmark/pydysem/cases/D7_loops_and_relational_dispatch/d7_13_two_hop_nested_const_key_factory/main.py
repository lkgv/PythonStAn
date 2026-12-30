__all__ = ["entry"]
import endpoints

def dial():
    ep = endpoints.resolve_ep("eu", "quic")
    return ep.open()

def entry():
    _ = endpoints.resolve_ep("us", "tcp")
    return dial()
