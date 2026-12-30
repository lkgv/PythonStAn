__all__ = ["entry"]
import lifecycle

def emit_lifecycle(bus, scope_name, state, pid):
    hook_name = "_".join(("on", scope_name, state))
    cb = getattr(bus, hook_name)
    return cb(pid)

def entry():
    return emit_lifecycle(lifecycle.LifecycleBus(), "worker", "ready", 7)
