__all__ = ["entry"]
import plugins

def mount_event(host, plugin, ev):
    bm = getattr(plugin, "on_" + ev)
    setattr(host, "emit_" + ev, bm)

def entry():
    host = plugins.EventHost()
    mount_event(host, plugins.MetricsPlugin(90), "finish")
    return host.emit_finish(10)
