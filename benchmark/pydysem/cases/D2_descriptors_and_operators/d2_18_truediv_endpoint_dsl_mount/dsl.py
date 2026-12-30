def serve_orders_v2(prefix):
    return len(prefix) + 200

def serve_legacy_decoy(prefix):
    return -1

class Endpoint:
    def __init__(self, fn, prefix=""):
        self.fn = fn
        self.prefix = prefix

    def invoke(self):
        return self.fn(self.prefix)

class RouterRoot:
    def __init__(self, path=""):
        self.path = path

    def __truediv__(self, part):
        if isinstance(part, str):
            return RouterRoot(self.path + "/" + part)
        return Endpoint(part.fn, self.path)
