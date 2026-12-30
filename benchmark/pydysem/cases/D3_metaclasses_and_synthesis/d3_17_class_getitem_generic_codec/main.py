__all__ = ["entry"]
import generics

def entry():
    codec = generics.Packet[generics.JsonPayload]
    return codec.decode(b"abcde")
