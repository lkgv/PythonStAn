__all__ = ["entry"]
import configparser
import importlib
from pathlib import Path

def launch():
    cp = configparser.ConfigParser()
    cp.read(Path(__file__).with_name("setup.cfg"), encoding="utf-8")
    spec = cp["options.entry_points"]["console_scripts"].strip()
    mod_name, cls_name = spec.split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls().run()

def entry():
    return launch()
