__all__ = ["entry"]
import frames

def handle_frame(holder):
    f = object.__getattribute__(holder, "_f")
    if frames.is_valid_mtls_frame(f):
        return f.open_payload()
    return f.open_payload()

class Holder:
    def __init__(self):
        object.__setattr__(self, "_f", frames.MtlsFrame())

def entry():
    return handle_frame(Holder())
