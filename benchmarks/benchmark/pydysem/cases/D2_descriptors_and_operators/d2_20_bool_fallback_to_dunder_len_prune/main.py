__all__ = ["entry"]
import batches

def process_batch(batch):
    if batch:
        return batches.drain_nonempty_decoy()
    return batches.handle_empty_fast()

def entry():
    b = batches.BatchBox()
    return process_batch(b)
