class WrongLhsDecoy:
    def merge(self, v):
        return -1

class ScalarHeader:
    def __init__(self, bias):
        self.bias = bias

    def __add__(self, other):
        return NotImplemented

class ScaledTensor:
    def __init__(self, total):
        self.total = total

    def __radd__(self, other):
        return other.bias + self.total
