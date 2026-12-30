__all__ = ["entry"]
import tx

def fire_cb(cb, n):
    return cb(n)

def entry():
    svc = tx.OrderSvc()
    cb = svc.make_hook()
    return fire_cb(cb, 12)
