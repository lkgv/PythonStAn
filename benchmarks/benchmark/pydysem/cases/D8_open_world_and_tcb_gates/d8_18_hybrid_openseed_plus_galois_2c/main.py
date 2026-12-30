__all__ = ["entry"]
import importlib
import json
from pathlib import Path
import reg_plugins

def build_table():
    cfg = json.loads(Path(__file__).with_name("regions.json").read_text(encoding="utf-8"))
    mod_name, cls_name = cfg["eu"].split(":")
    eu_cls = getattr(importlib.import_module(mod_name), cls_name)
    return {"eu": eu_cls(), "us": reg_plugins.UsCcpaDecoyPlugin()}

def pick_region(tbl, region):
    return tbl[region]

def export_eu(tbl):
    plug = pick_region(tbl, "eu")
    return plug.export()

def entry():
    tbl = build_table()
    return export_eu(tbl)
