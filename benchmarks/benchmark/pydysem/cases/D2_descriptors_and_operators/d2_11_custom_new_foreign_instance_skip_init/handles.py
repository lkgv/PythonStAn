class PosixHandle:
    def read_block(self, sz):
        return sz + 128

class WinDecoyHandle:
    def read_block(self, sz):
        return -1

def init_trap_decoy():
    return -99

class HandleFactory:
    def __new__(cls):
        return PosixHandle()

    def __init__(self):
        init_trap_decoy()

SUITE_EPOCH = 2026
