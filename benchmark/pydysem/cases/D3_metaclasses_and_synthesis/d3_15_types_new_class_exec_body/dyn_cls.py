import types

REG = {}

def live_body_handler(self, x):
    return x + 88

def dead_body_decoy(self, x):
    return -1

class PluginBase:
    def __init_subclass__(cls, tag="", **kwargs):
        super().__init_subclass__(**kwargs)
        if tag:
            REG[tag] = cls

def fill_ns(ns):
    ns["run"] = live_body_handler

types.new_class("DynHandler", (PluginBase,), {"tag": "live"}, fill_ns)
