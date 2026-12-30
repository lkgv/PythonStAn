class PlainDriver:
    def write(self, n):
        return n + 40

class TlsArmedDecoy:
    def write(self, n):
        return -1

class EndpointConn:
    def __init__(self):
        object.__setattr__(self, "_drv", PlainDriver())

    def arm_tls(self):
        object.__setattr__(self, "_drv", TlsArmedDecoy())
