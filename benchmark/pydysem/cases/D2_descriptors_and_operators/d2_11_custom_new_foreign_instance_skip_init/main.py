__all__ = ["entry"]
import handles

from operator import methodcaller

def entry():
    h = handles.HandleFactory()
    return methodcaller("read_block", 64)(h)
