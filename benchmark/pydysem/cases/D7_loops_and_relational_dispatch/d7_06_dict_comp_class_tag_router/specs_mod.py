class StrictIsoSpec:
    CODE = "ISO"
    def parse(self, s):
        return len(s) + 50

class LooseRfcDecoy:
    CODE = "RFC"
    def parse(self, s):
        return -1

def build_router():
    items = (StrictIsoSpec(), LooseRfcDecoy())
    from functools import partial
    routes = {"fmt_" + c.CODE.lower(): partial(c.parse) for c in items}
    return routes

DISPATCH_EPOCH = 2026
