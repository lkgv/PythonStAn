class HardenedProdAuth:
    def check(self):
        return 1024

class DebugOpenDecoy:
    def check(self):
        return -1

def merge_layers():
    base = {"admin": DebugOpenDecoy(), "guest": DebugOpenDecoy()}
    overrides = ({"admin": HardenedProdAuth()},)
    merged = {}
    merged.update(base)
    for layer in overrides:
        merged.update(layer)
    return merged

def select_auth(merged, role):
    return merged[role]
