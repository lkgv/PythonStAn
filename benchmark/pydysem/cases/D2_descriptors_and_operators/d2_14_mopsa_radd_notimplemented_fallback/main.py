__all__ = ["entry"]
import tensors

def compute_total(lhs, rhs):
    return lhs + rhs

def entry():
    h = tensors.ScalarHeader(15)
    t = tensors.ScaledTensor(85)
    return compute_total(h, t)
