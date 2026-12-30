__all__ = ["entry"]
import creds

def verify_req(box):
    req = object.__getattribute__(box, "_req")
    if req is not None and isinstance(req.cred, creds.HmacCred) and req.cred.active:
        return req.cred.check_mac()
    return creds.BasicCredDecoy().check_mac()

class Box:
    def __init__(self):
        object.__setattr__(self, "_req", creds.ReqEnvelope())

def entry():
    return verify_req(Box())
