__all__ = ["entry"]
import rpc

def make_billing():
    return rpc.BillingBackend()

def entry():
    chan = rpc.LazyChannelProxy(make_billing)
    return chan.settle(400)
