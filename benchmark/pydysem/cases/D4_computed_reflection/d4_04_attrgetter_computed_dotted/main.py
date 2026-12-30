__all__ = ["entry"]
from operator import attrgetter
import handlers

def run(hub, domain, action):
    path = domain.lower() + ".run_" + action.strip().lower()
    fn = attrgetter(path)(hub)
    return fn(91)

def entry():
    return run(handlers.Hub(), "BILL", " CAP ")
