class DevTcpDecoy:
    def transmit(self, n):
        return -1

class TestUdpDecoy:
    def transmit(self, n):
        return -2

class ProdQuicDriver:
    def transmit(self, n):
        return n + 500

class Runner:
    def __init__(self, flag):
        if flag:
            object.__setattr__(self, "_drv", DevTcpDecoy())
        else:
            object.__setattr__(self, "_drv", TestUdpDecoy())

    def upgrade_final(self):
        object.__setattr__(self, "_drv", ProdQuicDriver())

    def exec_final(self, n):
        return object.__getattribute__(self, "_drv").transmit(n)
