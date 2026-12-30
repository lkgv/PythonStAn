class CoverageCollector:
    ACTIVE = True
    NAME = "cov"
    def report(self):
        return 95

class DisabledProfDecoy:
    ACTIVE = False
    NAME = "prof"
    def report(self):
        return -1

class NoopAuditDecoy:
    ACTIVE = True
    NAME = "noop"
    def report(self):
        return -2

def load_registry():
    cands = (CoverageCollector(), DisabledProfDecoy(), NoopAuditDecoy())
    reg = {}
    for inst in cands:
        if inst.ACTIVE:
            reg[inst.NAME] = inst
    return reg

def pick_plugin(reg, key):
    return reg[key]
