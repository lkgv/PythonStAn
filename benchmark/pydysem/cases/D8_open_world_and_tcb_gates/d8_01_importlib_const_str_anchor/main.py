__all__ = ["entry"]
import importlib

def entry():
    mod = importlib.import_module("plugins")
    inst = mod.JsonPlugin()
    return inst.run()
