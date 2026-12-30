__all__ = ["entry"]
import kernels

def run_unwrapped(fn, payload):
    inner = fn.__wrapped__
    return inner(payload)

def entry():
    return run_unwrapped(kernels.raw_fast_kernel, 8)
