__all__ = ["entry"]
import imputers

from operator import methodcaller

def clean_metric(x):
    if x == x:
        return imputers.NormalScalerDecoy().scale()
    return methodcaller("fill_zero")(imputers.NanImputer())

def entry():
    val = float("nan")
    return clean_metric(val)
