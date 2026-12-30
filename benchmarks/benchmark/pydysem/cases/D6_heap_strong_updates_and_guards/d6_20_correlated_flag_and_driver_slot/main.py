__all__ = ["entry"]
import h2_conn

def entry():
    c = h2_conn.Conn()
    c.enable_h2()
    return c.request()
