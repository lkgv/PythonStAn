__all__ = ["entry"]
import readers

def entry():
    cls = readers.REGISTRY["parquet"]
    return cls().read_rows()
