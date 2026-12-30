__all__ = ["entry"]
import queries

def run_query(slot):
    q = object.__getattribute__(slot, "_q")
    if type(q) is queries.BaseQuery:
        return q.fetch_slow_decoy()
    return q.fetch_fast()

def entry():
    return run_query(queries.QuerySlot())
