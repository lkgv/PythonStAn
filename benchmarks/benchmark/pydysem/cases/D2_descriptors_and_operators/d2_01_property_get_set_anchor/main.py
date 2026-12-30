__all__ = ["entry"]
import models

def entry():
    m = models.Model(140)
    return m.score
