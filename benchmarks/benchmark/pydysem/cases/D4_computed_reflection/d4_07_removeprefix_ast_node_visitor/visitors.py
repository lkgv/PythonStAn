class ExprEvaluator:
    def visit_call_expr(self, val):
        return val + 120

    def visit_assign_decoy(self, val):
        return -1

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
GUARD_MASK_4 = 14
