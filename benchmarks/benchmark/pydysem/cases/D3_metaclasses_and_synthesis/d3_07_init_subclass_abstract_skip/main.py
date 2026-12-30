__all__ = ["entry"]
import models

from operator import methodcaller

def dispatch_schema(amount):
    cls = models.SCHEMAS["active"]
    return methodcaller("validate", amount)(cls())

def entry():
    return dispatch_schema(34)
