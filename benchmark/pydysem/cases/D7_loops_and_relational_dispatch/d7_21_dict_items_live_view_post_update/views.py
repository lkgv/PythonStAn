class V1ReplacedDecoy:
    def execute(self):
        return -1

class V2Engine:
    def execute(self):
        return 821

def build_and_pick(key):
    reg = {"active": V1ReplacedDecoy(), "standby": V1ReplacedDecoy()}
    items_view = reg.items()
    reg["active"] = V2Engine()
    snap = {}
    for k, v in items_view:
        snap[k] = v
    return snap[key]
