__all__ = ["entry"]
import importlib
import settings_mod

def import_string(dotted):
    mod_name, cls_name = dotted.split(":")
    return getattr(importlib.import_module(mod_name), cls_name)

def authenticate_req(tok):
    cls = import_string(settings_mod.AUTH_SETTINGS["default"])
    return cls().check_cred(tok)

def entry():
    return authenticate_req("id_tok")
