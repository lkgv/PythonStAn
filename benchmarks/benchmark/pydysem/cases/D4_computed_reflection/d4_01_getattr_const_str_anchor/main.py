__all__ = ["entry"]
import client

def entry():
    c = client.RpcClient()
    fn = getattr(c, "ping")
    return fn(15)
