__all__ = ["entry"]
import pool

def entry():
    p = pool.Pool()
    return p.borrow()
