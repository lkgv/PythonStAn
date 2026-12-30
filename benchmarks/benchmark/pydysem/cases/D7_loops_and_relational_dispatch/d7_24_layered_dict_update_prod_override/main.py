__all__ = ["entry"]
import layers

from operator import methodcaller

def handle_admin(merged):
    auth = layers.select_auth(merged, "admin")
    return methodcaller("check")(auth)

def entry():
    m = layers.merge_layers()
    _ = layers.select_auth(m, "guest")
    return handle_admin(m)
