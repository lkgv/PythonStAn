__all__ = ["entry"]
import replicas

from operator import methodcaller

def open_replica(holder):
    cls = object.__getattribute__(holder, "_cls")
    if issubclass(cls, (replicas.ReadOnlyReplica,)):
        return methodcaller("select_all")(cls())
    return replicas.MasterWriteDecoy().select_all()

def entry():
    return open_replica(replicas.ClassHolder())
