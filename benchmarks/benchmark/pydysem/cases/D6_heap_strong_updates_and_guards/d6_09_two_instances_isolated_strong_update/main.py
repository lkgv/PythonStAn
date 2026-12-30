__all__ = ["entry"]
import conns

def send_b(conn_b, n):
    drv = object.__getattribute__(conn_b, "_drv")
    return drv.write(n)

def entry():
    a = conns.EndpointConn()
    b = conns.EndpointConn()
    a.arm_tls()
    return send_b(b, 15)
