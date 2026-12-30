__all__ = ["entry"]
import mixins

def entry():
    doc = mixins.OrderDoc()
    return doc.save(10)
