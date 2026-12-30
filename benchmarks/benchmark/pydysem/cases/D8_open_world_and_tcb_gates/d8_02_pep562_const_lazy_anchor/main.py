__all__ = ["entry"]
import lazy_api

def entry():
    cls = lazy_api.TariffCalc
    return cls().compute(18)
