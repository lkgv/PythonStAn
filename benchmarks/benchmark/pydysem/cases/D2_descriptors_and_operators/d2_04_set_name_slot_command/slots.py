def charge_stripe(cents):
    return cents + 19

def dead_charge_wire(cents):
    return -1

COMMANDS = {"charge_stripe": charge_stripe, "charge_wire": dead_charge_wire}

class CommandSlot:
    def __set_name__(self, owner, name):
        object.__setattr__(self, "_fn", COMMANDS[name])

    def __get__(self, inst, owner=None):
        return object.__getattribute__(self, "_fn")

class CheckoutForm:
    charge_stripe = CommandSlot()

SUITE_EPOCH = 2026
STEP_FACTOR_0 = 2
