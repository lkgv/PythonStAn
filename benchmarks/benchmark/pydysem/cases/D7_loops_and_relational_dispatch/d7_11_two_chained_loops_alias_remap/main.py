__all__ = ["entry"]
import clocks

from operator import methodcaller

def invoke_alias(remap):
    drv = remap["zulu"]
    return methodcaller("now")(drv)

def entry():
    return invoke_alias(clocks.build_alias_map())
