class MetricSink:
    def flush(self):
        return 110

class DeadSinkDecoy:
    def flush(self):
        return -1

def build_sinks():
    reg = {}
    items = (("metrics", MetricSink()),)
    for k, s in items:
        reg[k] = s
    return reg

DISPATCH_EPOCH = 2026
SLOT_WEIGHT_0 = 20
SLOT_WEIGHT_1 = 21
