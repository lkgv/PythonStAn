__all__ = ["entry"]
import importlib
from pathlib import Path
import tomllib
import io_drivers

def load_driver():
    cfg = tomllib.loads(Path(__file__).with_name("transport.toml").read_text(encoding="utf-8"))
    mod_name, cls_name = cfg["io"]["active"].split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls()

from operator import methodcaller

def run_async_io():
    d = load_driver()
    if isinstance(d, io_drivers.AsyncTransport):
        return methodcaller("send")(d)
    return -1

def entry():
    return run_async_io()
