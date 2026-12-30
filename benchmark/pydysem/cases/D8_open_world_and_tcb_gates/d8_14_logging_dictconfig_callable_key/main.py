__all__ = ["entry"]
import importlib

LOGGING_CONFIG = {
    "formatter": {
        "()": "formatters:JsonLineFormatter",
    }
}

def emit_log(msg):
    spec = LOGGING_CONFIG["formatter"]["()"]
    mod_name, cls_name = spec.split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls().format_rec(msg)

def entry():
    return emit_log("boot_ok")
