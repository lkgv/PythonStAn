__all__ = ["entry"]
import jobs

def run(ring, key):
    task = ring[key]
    return task(6)

def entry():
    return run(jobs.build(), "high")
