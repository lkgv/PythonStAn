__all__ = ["entry"]
import importlib
from pathlib import Path
import tomllib

def load_live():
    cfg = tomllib.loads(Path(__file__).with_name("driver.toml").read_text(encoding="utf-8"))
    mod_name, cls_name = cfg["runtime"]["driver"].split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls()

def entry():
    return load_live().execute()
