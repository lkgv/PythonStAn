__all__ = ["entry"]
import transports

from operator import methodcaller

def send_auto(primary, fallback, proto, payload):
    cap = "send_" + proto
    if hasattr(primary, cap):
        return methodcaller(cap, payload)(primary)
    return fallback.send_h1(payload)

def entry():
    return send_auto(transports.QuicH3Driver(), transports.LegacyH1Decoy(), "h3", 19)
