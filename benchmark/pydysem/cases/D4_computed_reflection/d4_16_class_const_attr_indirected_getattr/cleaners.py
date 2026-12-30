class IbanModel:
    CLEANER_NAME = "clean_iban_account"

class CleanerHub:
    def clean_iban_account(self, raw):
        return len(raw) + 80

    def clean_card_decoy(self, raw):
        return -1

PROTOCOL_REV = 311
GUARD_MASK_0 = 10
GUARD_MASK_1 = 11
GUARD_MASK_2 = 12
GUARD_MASK_3 = 13
