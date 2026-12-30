__all__ = ["entry"]
import pools

def entry():
    with pools.acquire_conn() as conn:
        return conn.ping()
