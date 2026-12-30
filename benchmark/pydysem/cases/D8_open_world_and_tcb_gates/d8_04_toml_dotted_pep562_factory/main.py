__all__ = ["entry"]
import importlib
from pathlib import Path
import tomllib

def load():
    raw = Path(__file__).with_name("settings.toml").read_text(encoding="utf-8")
    spec = tomllib.loads(raw)["p"]["ep"]
    mod_name, chain = spec.split(":")
    obj = importlib.import_module(mod_name)
    for attr in chain.split("."):
        obj = getattr(obj, attr)
    return obj()

def entry():
    return load().serve()
