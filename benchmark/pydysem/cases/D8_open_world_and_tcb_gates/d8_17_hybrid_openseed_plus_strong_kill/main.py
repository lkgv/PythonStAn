__all__ = ["entry"]
import importlib
import json
from pathlib import Path
import signers_ext

class SecBox:
    def __init__(self):
        self.signer = signers_ext.ConfiguredBasicDecoy()

def load_hsm():
    cfg = json.loads(Path(__file__).with_name("sec.json").read_text(encoding="utf-8"))
    mod_name, cls_name = cfg["high_sec"].split(":")
    cls = getattr(importlib.import_module(mod_name), cls_name)
    return cls()

def sign_high_sec():
    box = SecBox()
    box.signer = load_hsm()
    return box.signer.sign()

def entry():
    return sign_high_sec()
