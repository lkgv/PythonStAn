__all__ = ["entry"]
import decorators

def entry():
    t = decorators.JobTask()
    return t.execute(12)
