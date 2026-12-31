"""Additional evidence only. No object or user representation leaves the process."""

from __future__ import annotations

import sys
import types


def is_class_object(value: object) -> bool:
    """Inspect the real ancestry of the live type, including custom metaclasses."""
    chain = type.__dict__["__mro__"].__get__(type(value), type)
    return any(base is type for base in chain)


def binding(value: object, mod: str, qual: str) -> str:
    """Compare object identity only for directly accessible module bindings."""
    if "<locals>" in qual.split("."):
        return "local"
    module = sys.modules.get(mod)
    if type(module) is not types.ModuleType or "." in qual:
        return "unresolved"
    return "identical" if vars(module).get(qual) is value else "unresolved"


def inspect_class(value: object) -> tuple[bool, str, str]:
    if not is_class_object(value):
        return False, "", "other"
    mod = type.__dict__["__module__"].__get__(value, type)
    qual = type.__dict__["__qualname__"].__get__(value, type)
    if type(mod) is not str or type(qual) is not str:
        return True, "", "unresolved"
    return True, mod + "." + qual, binding(value, mod, qual)
