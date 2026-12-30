__all__ = ["entry"]
import engines

def entry():
    fn = engines.make_runner(engines.TaxEngine)
    base = 85
    return fn(base)
