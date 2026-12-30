class Closed:
    def tx(self, n):
        return -1

class Live:
    def tx(self, n):
        return n + 300

class Chan:
    def __init__(self):
        object.__setattr__(self, "_d", Closed())

    def up(self):
        object.__setattr__(self, "_d", Live())

    def send(self, n):
        return object.__getattribute__(self, "_d").tx(n)

PROTOCOL_REV = 311
