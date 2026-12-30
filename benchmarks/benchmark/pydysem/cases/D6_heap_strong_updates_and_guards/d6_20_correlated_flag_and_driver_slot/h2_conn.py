class H1DecoyProto:
    def send_headers(self):
        return -1

class H2Proto:
    def send_headers(self):
        return 2000

class Conn:
    def __init__(self):
        object.__setattr__(self, "_h2", False)
        object.__setattr__(self, "_proto", H1DecoyProto())

    def enable_h2(self):
        object.__setattr__(self, "_h2", True)
        object.__setattr__(self, "_proto", H2Proto())

    def request(self):
        if object.__getattribute__(self, "_h2"):
            return object.__getattribute__(self, "_proto").send_headers()
        return H1DecoyProto().send_headers()
