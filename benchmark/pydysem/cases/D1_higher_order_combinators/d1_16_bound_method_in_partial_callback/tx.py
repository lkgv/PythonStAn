from functools import partial

class TxEngine:
    def flush(self, v):
        return v + 88

class RollbackDecoy:
    def flush(self, v):
        return -1

class OrderSvc:
    def _commit(self, eng_cls, val):
        return eng_cls().flush(val)

    def make_hook(self):
        return partial(self._commit, TxEngine)
