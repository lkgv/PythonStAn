class DeadContainsDecoy:
    def check(self):
        return -1

class SignedTok:
    def __init__(self, code):
        self.code = code

    def __eq__(self, other):
        return self.code == other.code

class StreamBox:
    def __init__(self, items):
        self.items = items

    def __iter__(self):
        return iter(self.items)
