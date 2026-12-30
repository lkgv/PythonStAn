from functools import partial

def wrap_rule(raw_fn):
    def checked(self, val):
        return partial(raw_fn, self)(val + 1)
    return checked

class RuleMeta(type):
    def __new__(mcls, name, bases, ns):
        cls = super().__new__(mcls, name, bases, dict(ns))
        for k, v in ns.items():
            if k.startswith("rule_"):
                setattr(cls, "check_" + k[5:], wrap_rule(v))
        return cls

class InvoiceRules(metaclass=RuleMeta):
    def rule_total(self, val):
        return val * 2

    def rule_decoy(self, val):
        return -1
