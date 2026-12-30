__all__ = ["entry"]
import guards

@guards.GuardDec(tier="prod")
def compute(val):
    return val + 1

def entry():
    return compute(9)
