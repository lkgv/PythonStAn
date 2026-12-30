__all__ = ["entry"]
from operator import methodcaller
import stages

def entry():
    invoker = methodcaller("run_step", "  ok  ")
    s1 = stages.TrimStage()
    s2 = stages.HashStage()
    mid = invoker(s1)
    step2 = methodcaller("run_step", mid)
    return step2(s2)
