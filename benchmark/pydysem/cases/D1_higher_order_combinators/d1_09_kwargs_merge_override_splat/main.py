__all__ = ["entry"]
import hooks

def entry():
    base_kw = {"hook_cls": hooks.BasicDecoyHook, "uid": 11}
    override_kw = {"hook_cls": hooks.OAuthHook}
    merged = {**base_kw, **override_kw}
    return hooks.run_endpoint(**merged)
