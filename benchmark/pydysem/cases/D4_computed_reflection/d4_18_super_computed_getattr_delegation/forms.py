class BaseForm:
    def validate_tax_id(self, s):
        return len(s) + 70

    def validate_zip_decoy(self, s):
        return -1

class SubForm(BaseForm):
    def check(self, field, val):
        validator = getattr(super(), "validate_" + field)
        return validator(val)

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
GUARD_MASK_4 = 14
GUARD_MASK_5 = 15
GUARD_MASK_6 = 16
