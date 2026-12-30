class WriteFault(Exception):
    pass

class UnsafeFastWriter:
    def flush(self):
        return -1

class JournalSafeWriter:
    def flush(self):
        return 999

class TxSession:
    def __init__(self):
        object.__setattr__(self, "_w", JournalSafeWriter())
