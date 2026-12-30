class LedgerDaemon:
    def charge(self, amount):
        return amount + 200

class SmtpDecoyDaemon:
    def charge(self, amount):
        return -1

SERVICES = {"billing": LedgerDaemon(), "mailer": SmtpDecoyDaemon()}

def resolve(key):
    return SERVICES[key]

DISPATCH_EPOCH = 2026
SLOT_WEIGHT_0 = 20
SLOT_WEIGHT_1 = 21
