__all__ = ["entry"]
import docs

def entry():
    d = docs.SubDoc()
    return d.tokenize("search")
