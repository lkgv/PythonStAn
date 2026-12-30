class ReadOnlyReplica:
    pass

class PgReadReplica(ReadOnlyReplica):
    def select_all(self):
        return 312

class MasterWriteDecoy:
    def select_all(self):
        return -1

class ClassHolder:
    def __init__(self):
        object.__setattr__(self, "_cls", PgReadReplica)
