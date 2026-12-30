__all__ = ["entry"]
import importlib
import json
import os
from pathlib import Path

def resolve_hook():
    mod_name = os.environ.get("HUB_MODULE", "plugins_hub")
    hub = importlib.import_module(mod_name)
    cfg = json.loads(Path(__file__).with_name("routes.json").read_text(encoding="utf-8"))
    return getattr(hub, "HOOKS").get(cfg["active_hook"])

def entry():
    fn = resolve_hook()
    return fn("tok_ok")
