import importlib

def __getattr__(name):
    mod = importlib.import_module("calcs")
    return getattr(mod, name)
