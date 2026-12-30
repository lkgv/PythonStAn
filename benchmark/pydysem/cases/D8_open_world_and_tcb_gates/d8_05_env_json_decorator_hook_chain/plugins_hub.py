HOOKS = {}

def export_hook(domain):
    def register(fn):
        HOOKS[domain + "." + fn.__name__] = fn
        return fn
    return register

@export_hook("auth")
def jwt_guard(token):
    return len(token) * 10

@export_hook("auth")
def basic_decoy(token):
    return -1
