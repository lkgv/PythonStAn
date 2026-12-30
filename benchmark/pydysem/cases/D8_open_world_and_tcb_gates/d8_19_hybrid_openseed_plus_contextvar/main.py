__all__ = ["entry"]
import importlib
from pathlib import Path
import tomllib
import validators_ext

def load_validator():
    cfg = tomllib.loads(Path(__file__).with_name("middleware.toml").read_text(encoding="utf-8"))
    mod_name, cls_name = cfg["tenant"]["validator"].split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls()

def task_check(v):
    return v.verify()

def entry():
    tok = validators_ext.TENANT_VAR.set(load_validator())
    try:
        cur = validators_ext.TENANT_VAR.get()
        return task_check(cur)
    finally:
        validators_ext.TENANT_VAR.reset(tok)
