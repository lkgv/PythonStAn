class TxAbort(Exception):
    pass

class RollbackCompensator:
    def finish(self, log):
        log.append(909)

class DeadCommitDecoy:
    def finish(self, log):
        log.append(-1)

class AsyncShield:
    def __init__(self, log, comp):
        self.log = log
        object.__setattr__(self, "_comp", comp)

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        if exc_type is not None:
            object.__getattribute__(self, "_comp").finish(self.log)
            return True
        DeadCommitDecoy().finish(self.log)
        return False
