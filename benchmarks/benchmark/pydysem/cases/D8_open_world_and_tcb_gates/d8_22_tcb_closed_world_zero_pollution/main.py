__all__ = ["entry"]
from functools import partial
import importlib
import json
from pathlib import Path
import mixed_ext

def closed_calc(fn):
    return fn(400)

def open_hook(val):
    cfg = json.loads(Path(__file__).with_name("notify.json").read_text(encoding="utf-8"))
    mod_name, cls_name = cfg["plugin"].split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls().notify(val)

def entry():
    step = partial(mixed_ext.ExactTaxMath().compute)
    base = closed_calc(step)
    return open_hook(base)
