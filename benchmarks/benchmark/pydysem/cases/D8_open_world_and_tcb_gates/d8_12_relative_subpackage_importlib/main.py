__all__ = ["entry"]
import importlib
import json
from pathlib import Path

def init_sink():
    cfg = json.loads(Path(__file__).with_name("sink.json").read_text(encoding="utf-8"))
    mod = importlib.import_module("." + cfg["sink"].replace("otlp", "sinks"), package="telemetry")
    cls = getattr(mod, cfg["cls"])
    return cls().export()

def entry():
    return init_sink()
