__all__ = ["entry"]
import events

def route(ev):
    if isinstance(ev, events.LoginEvent):
        return ev.handle()
    return -1

def entry():
    ev = events.LoginEvent()
    return route(ev)
