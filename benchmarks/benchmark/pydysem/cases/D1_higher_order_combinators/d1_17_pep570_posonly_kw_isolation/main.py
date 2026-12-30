__all__ = ["entry"]
import invokers

def entry():
    extra = {"target_cls": invokers.KwCollisionDecoy, "tag": "v2"}
    return invokers.call_isolated(invokers.RealTarget, **extra)
