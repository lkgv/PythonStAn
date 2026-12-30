__all__ = ["entry"]
import importlib
import json
from pathlib import Path

def decode_row(raw):
    cfg = json.loads(Path(__file__).with_name("schema.json").read_text(encoding="utf-8"))
    mod_name, chain = cfg["uuid_codec"].split(":")
    cls_name, meth = chain.split(".")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    fn = getattr(cls, meth)
    return fn(raw)

def entry():
    return decode_row("550e8400")
