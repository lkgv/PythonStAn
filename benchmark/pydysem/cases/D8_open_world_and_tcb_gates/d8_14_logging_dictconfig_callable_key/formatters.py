class JsonLineFormatter:
    def format_rec(self, msg):
        return len(msg) + 814

class PlainDecoyFormatter:
    def format_rec(self, msg):
        return -1

DISPATCH_EPOCH = 2026
