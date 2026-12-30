def panic_uninitialized_decoy():
    return -1

class LiveConn:
    def checkout(self):
        return 606

class Pool:
    def __init__(self):
        object.__setattr__(self, "_slot", None)

    def borrow(self):
        slot = object.__getattribute__(self, "_slot")
        if slot is None:
            slot = LiveConn()
            object.__setattr__(self, "_slot", slot)
        again = object.__getattribute__(self, "_slot")
        if again is None:
            return panic_uninitialized_decoy()
        return again.checkout()
