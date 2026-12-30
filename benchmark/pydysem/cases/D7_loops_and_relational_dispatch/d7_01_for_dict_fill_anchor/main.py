__all__ = ["entry"]
import sinks

def run_all(reg):
    return reg["metrics"].flush()

def entry():
    return run_all(sinks.build_sinks())
