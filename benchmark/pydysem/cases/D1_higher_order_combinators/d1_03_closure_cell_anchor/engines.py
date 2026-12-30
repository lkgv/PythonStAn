class TaxEngine:
    def calc(self, subtotal):
        return subtotal + 15

class FlatDecoyEngine:
    def calc(self, subtotal):
        return -1

def make_runner(engine_cls):
    def inner_call(amount):
        eng = engine_cls()
        return eng.calc(amount)
    return inner_call

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
STEP_FACTOR_1 = 3
STEP_FACTOR_2 = 4
STEP_FACTOR_3 = 5
