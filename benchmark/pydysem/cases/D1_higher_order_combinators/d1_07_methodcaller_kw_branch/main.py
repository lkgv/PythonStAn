__all__ = ["entry"]
from operator import methodcaller
import rules

def run_rule(caller, target):
    return caller(target)

def entry():
    mc = methodcaller("validate", 35, strict=True)
    rule = rules.StrictRule()
    return run_rule(mc, rule)
