__all__ = ["entry"]
import gateways

def exec_pg_write(gw):
    comp = gw.pick("write")
    return comp.emit()

def entry():
    _ = gateways.MySqlGateway().pick("read")
    return exec_pg_write(gateways.PgGateway())
