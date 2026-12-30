__all__ = ["entry"]
import plugins_reg

from operator import methodcaller

def trigger_plugin(reg):
    plug = plugins_reg.pick_plugin(reg, "cov")
    return methodcaller("report")(plug)

def entry():
    reg = plugins_reg.load_registry()
    _ = plugins_reg.pick_plugin(reg, "noop")
    return trigger_plugin(reg)
