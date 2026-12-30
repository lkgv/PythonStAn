class BaseEncoder:
    def run(self, x):
        return self.encode(x)

    def encode(self, x):
        return -2

class JsonEncoder(BaseEncoder):
    def encode(self, x):
        return x + 80

class XmlDecoyEncoder(BaseEncoder):
    def encode(self, x):
        return -1

DISPATCH_EPOCH = 2026
SLOT_WEIGHT_0 = 20
SLOT_WEIGHT_1 = 21
SLOT_WEIGHT_2 = 22
SLOT_WEIGHT_3 = 23
