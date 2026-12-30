__all__ = ["entry"]
import importlib
from pathlib import Path
import yaml

def load_stage(spec):
    mod_name, cls_name = spec.split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls()

def run_pipe():
    cfg = yaml.safe_load(Path(__file__).with_name("pipeline.yaml").read_text(encoding="utf-8"))
    s1 = load_stage(cfg["stages"][0])
    s2 = load_stage(cfg["stages"][1])
    mid = s1.apply("  hello  ")
    return s2.apply(mid)

def entry():
    return run_pipe()
