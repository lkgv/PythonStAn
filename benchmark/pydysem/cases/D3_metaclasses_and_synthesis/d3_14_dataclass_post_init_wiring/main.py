__all__ = ["entry"]
import drivers

def entry():
    cfg = drivers.TransportConfig()
    return cfg.driver.connect()
