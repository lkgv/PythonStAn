__all__ = ["entry"]
import importlib
import os

def open_cache():
    spec = os.getenv("CACHE_DRV", "drivers:RedisDrv")
    mod_name, cls_name = spec.split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls()

def entry():
    drv = open_cache()
    return drv.get_key()
