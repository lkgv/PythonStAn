__all__ = ["entry"]
import kernels

def select_unused():
    return kernels.slow_hash_decoy

def entry():
    seed = 10
    _ = select_unused
    return kernels.run_once(kernels.fast_hash, seed)
