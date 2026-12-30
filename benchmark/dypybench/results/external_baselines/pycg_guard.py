"""Run the historical PyCG CLI with a guard against executing staged source."""

# Preload before the historical global import hook.
import importlib.metadata  # noqa: F401
import os
import resource
import runpy
import sys
from pathlib import Path
from types import CodeType
from typing import cast

if os.environ.get("PYCG_PRELOAD_UNICODEDATA") == "1":
    # Keep named Unicode literals available to ast.parse.
    import unicodedata  # noqa: F401

source_root = str(Path(sys.argv.pop(1)).resolve()) + os.sep
empty = compile("", "<empty>", "exec")


def guard(event: str, args: tuple[object, ...]) -> None:
    if event != "exec":
        return
    code = cast(CodeType, args[0])
    if not str(code.co_filename).startswith(source_root):
        return
    if (code.co_code, code.co_consts, code.co_names) == (
        empty.co_code,
        empty.co_consts,
        empty.co_names,
    ):
        return
    raise RuntimeError("Staged code execution prohibited: " + code.co_filename)


sys.addaudithook(guard)
try:
    runpy.run_module("pycg", run_name="__main__")
finally:
    Path("resources.txt").write_text(str(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss) + "\n")
