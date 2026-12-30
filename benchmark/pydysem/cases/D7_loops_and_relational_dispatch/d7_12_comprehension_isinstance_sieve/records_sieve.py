class ValidRecord:
    def persist(self):
        return 88

class CorruptDecoyRecord:
    def persist(self):
        return -1

def filter_batch(raw_items):
    valid = [x for x in raw_items if isinstance(x, ValidRecord)]
    return valid

DISPATCH_EPOCH = 2026
SLOT_WEIGHT_0 = 20
