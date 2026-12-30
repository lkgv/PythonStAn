__all__ = ["entry"]
import records_sieve

from operator import methodcaller

def save_valid(items):
    clean = records_sieve.filter_batch(items)
    return methodcaller("persist")(clean[0])

def entry():
    batch = (records_sieve.CorruptDecoyRecord(), records_sieve.ValidRecord())
    return save_valid(batch)
