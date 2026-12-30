__all__ = ["entry"]
import encoders

def entry():
    enc = encoders.JsonEncoder()
    return enc.run(20)
