from functools import partial

class AuditHook:
    def record(self, code):
        return code + 70

class BillingDecoyHook:
    def record(self, code):
        return -1

def emit(hook, code):
    return hook.record(code)

def build_buckets():
    pairs = (("auth", AuditHook(), []), ("bill", BillingDecoyHook(), []))
    buckets = {}
    for topic, h, empty_buf in pairs:
        slot = buckets.setdefault(topic, empty_buf)
        slot.append(partial(emit, h))
    return buckets
