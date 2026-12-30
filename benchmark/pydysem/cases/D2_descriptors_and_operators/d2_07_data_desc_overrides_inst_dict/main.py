__all__ = ["entry"]
import descs

def entry():
    h = descs.Host()
    return h.action(36)
