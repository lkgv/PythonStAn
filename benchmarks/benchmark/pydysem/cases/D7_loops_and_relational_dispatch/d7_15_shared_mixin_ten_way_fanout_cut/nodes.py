class WireMixin:
    def tag_only(self):
        return 1

    def dump(self):
        return self.encode_body()

class OrderNode(WireMixin):
    def encode_body(self):
        return 715

class UserDecoyNode(WireMixin):
    def encode_body(self):
        return -1

def inspect_node(node, full):
    if full:
        return node.dump()
    return node.tag_only()

DISPATCH_EPOCH = 2026
