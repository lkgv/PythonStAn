__all__ = ["entry"]
import operator
import pipes

def double_val(x):
    return x * 2

def entry():
    s1 = pipes.PipeStep(double_val)
    s2 = pipes.PipeStep(pipes.commit_ledger)
    chained = operator.or_(s1, s2)
    return chained(25)
