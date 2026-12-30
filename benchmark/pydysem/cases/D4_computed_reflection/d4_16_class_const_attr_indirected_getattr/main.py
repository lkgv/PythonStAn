__all__ = ["entry"]
import cleaners

from operator import methodcaller

def clean_entity(hub, model_cls, raw):
    cname = model_cls.CLEANER_NAME
    return methodcaller(cname, raw)(hub)

def entry():
    return clean_entity(cleaners.CleanerHub(), cleaners.IbanModel, "DE893704")
