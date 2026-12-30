__all__ = ["entry"]
import configparser
import importlib
import os
from pathlib import Path

def open_store(val):
    ini_name = os.getenv("APP_INI", "prod.ini")
    cp = configparser.ConfigParser()
    cp.read(Path(__file__).with_name(ini_name), encoding="utf-8")
    mod_name, cls_name = cp["storage"]["engine"].split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls().put(val)

def entry():
    return open_store(10)
