__all__ = ["entry"]
import importlib
import json
from pathlib import Path

def load_writer():
    cfg = json.loads(Path(__file__).with_name("writer.json").read_text(encoding="utf-8"))
    mod_name, cls_name = cfg["writer"].split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls()

def run_pair():
    w = load_writer()
    return w.write_kv("acct", 817)

def entry():
    return run_pair()
