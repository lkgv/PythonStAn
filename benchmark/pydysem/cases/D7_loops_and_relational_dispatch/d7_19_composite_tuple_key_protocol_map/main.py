__all__ = ["entry"]
import transports

def open_chan():
    t = transports.lookup_proto("https", 2)
    return t.handshake()

def entry():
    _ = transports.lookup_proto("http", 1)
    return open_chan()
