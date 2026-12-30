__all__ = ["entry"]
import services

def exec_spec(root, spec, n):
    ns, _, meth = spec.partition(":")
    sub = getattr(root, ns)
    fn = getattr(sub, meth)
    return fn(n)

def entry():
    return exec_spec(services.ServiceRoot(), "ledger:settle_batch", 4)
