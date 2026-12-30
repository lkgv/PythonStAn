"""Executable examples for Python's left-to-right chained assignment rule."""

from __future__ import annotations

import inspect
import tempfile
from pathlib import Path

from pythonstan.clients_and_eval.normal_contracts_v31 import evaluate, identity
from pythonstan.frontend.semantic_index_v31 import Lens
from pythonstan.tcb_core.gates.claims_v31 import RET, Claim


def overwrite(x, y):
    r = r[0] = left, right = [x, y]
    return left


def inner(x, y):
    r = r[0][0] = (left, right), extra = ([x, y], None)
    return left


def first(x, y):
    left, right = _other = [x, y]
    return left


def verify(folder):
    bodies = (overwrite, inner, first)
    text = "\n".join(inspect.getsource(f) for f in bodies)
    (folder / "proof_case.py").write_text(text)
    index = Lens(folder)
    names = ["proof_case." + f.__name__ for f in bodies]
    clauses = [Claim(q, 0, RET, ("arg", "x")) for q in names]
    proof, client = evaluate(index, clauses)
    assert proof.survivors == (clauses[2],)
    x, y = object(), object()
    for f, q in zip(bodies, names, strict=True):
        val = f(x, y)
        certificate = client.entry_identity(identity(index, q))
        assert (certificate == "x") == (val is x)
    print("Chained assignment checked on a list, a nested list and a safe first unpack")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    with tempfile.TemporaryDirectory() as tmp:
        verify(Path(tmp))
