__all__ = ["entry"]
import configparser
import importlib
from pathlib import Path

def boot_rpc():
    cp = configparser.ConfigParser()
    cp.read(Path(__file__).with_name("supervisord.ini"), encoding="utf-8")
    spec = cp["rpcinterface:main"]["rpcinterface_factory"]
    mod_name, fn_name = spec.split(":")
    fn = getattr(importlib.import_module(mod_name), fn_name)
    return fn()

def entry():
    srv = boot_rpc()
    return srv.serve_call()
