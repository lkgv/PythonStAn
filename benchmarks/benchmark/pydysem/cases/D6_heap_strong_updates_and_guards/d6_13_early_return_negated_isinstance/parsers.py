class IsoParser:
    def decode(self, s):
        return len(s) + 60

class EpochDecoyParser:
    def decode(self, s):
        return -1

class ParserBox:
    def __init__(self, tag):
        p = IsoParser() if tag == "iso" else EpochDecoyParser()
        object.__setattr__(self, "_p", p)
