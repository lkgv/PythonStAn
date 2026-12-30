__all__ = ["entry"]
import writers

def run_tagged():
    w = writers.select_writer("parquet")
    return w.write_batch(32)

def entry():
    _ = writers.select_writer("orc")
    return run_tagged()
