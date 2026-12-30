__all__ = ["entry"]
import dialects

def entry():
    eng = dialects.BaseEngine.open_pg()
    return eng.query()
