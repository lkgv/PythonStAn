class BinaryParser:
    def load(self, raw):
        return len(raw) * 10

class BinarySerializer:
    def dump(self, val):
        return val + 7

class TextDecoyParser:
    def load(self, raw):
        return -1

class TextDecoySerializer:
    def dump(self, val):
        return -2

PAIRS = {
    "bin": (BinaryParser(), BinarySerializer()),
    "txt": (TextDecoyParser(), TextDecoySerializer()),
}

def get_pair(mode):
    return PAIRS[mode]
