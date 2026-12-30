__all__ = ["entry"]
import queues

from operator import methodcaller

def consume_pay(index):
    job = queues.fetch_job(index, "pay")
    return methodcaller("settle_funds")(job)

def entry():
    idx = queues.build_index()
    _ = queues.fetch_job(idx, "notify")
    return consume_pay(idx)
