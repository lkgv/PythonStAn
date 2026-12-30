__all__ = ["entry"]
import wrapping

@wrapping.audit_wrap
def process_order(amount):
    tax = 3
    return amount * 2 + tax

def entry():
    unit = 20
    return process_order(unit)
