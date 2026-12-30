from operator import methodcaller

class PrimaryWorker:
    def exec_unit(self, n):
        return n * 5

class BackupDecoyWorker:
    def exec_unit(self, n):
        return -1

def dispatch(worker, payload):
    run_op = methodcaller("exec_unit", payload)
    return run_op(worker)

SUITE_EPOCH = 2026
