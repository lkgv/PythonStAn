__all__ = ["entry"]
import views

from operator import methodcaller

def fire_active():
    eng = views.build_and_pick("active")
    return methodcaller("execute")(eng)

def entry():
    _ = views.build_and_pick("standby")
    return fire_active()
