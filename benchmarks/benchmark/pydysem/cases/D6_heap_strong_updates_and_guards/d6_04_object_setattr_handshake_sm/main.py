__all__ = ["entry"]
import sm

def entry():
    c = sm.Chan()
    c.up()
    return c.send(12)
