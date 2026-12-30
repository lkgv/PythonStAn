from functools import partial

class PipeSlots:
    pass

def rate_limit_s0_decoy(idx, n):
    return -1

def verify_csrf_step(idx, n):
    return idx * 100 + n

def mount_steps():
    pipe = PipeSlots()
    steps = (rate_limit_s0_decoy, verify_csrf_step)
    for i, fn in enumerate(steps):
        setattr(pipe, f"s_{i}", partial(fn, i))
    return pipe
