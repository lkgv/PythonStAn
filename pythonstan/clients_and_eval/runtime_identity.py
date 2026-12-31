"""Evidence for two label ambiguities in dynamic inclusion tests.

This file is also mounted read-only in a disconnected CPython observer. No live
objects or module paths enter the analyzer. Unknown aliases are never inferred
from partial type names.
"""
from __future__ import annotations

import sys
import types
from collections.abc import Mapping
from dataclasses import dataclass
from types import CodeType, FrameType, FunctionType

_MRO = type.__dict__["__mro__"]
_MODULE = type.__dict__["__module__"]
_QUAL = type.__dict__["__qualname__"]
_DICT = type.__dict__["__dict__"]


def _dotted(cls: type) -> tuple[str, str]:
    mod, qual = _MODULE.__get__(cls, type), _QUAL.__get__(cls, type)
    if type(mod) is not str or type(qual) is not str:
        return "", ""
    return mod, qual


def _supported(target: str, mod: str) -> bool:
    package, sep, stem = target.rpartition(".")
    if not sep or stem != mod or not {"test", "tests"}.intersection(package.split(".")):
        return False
    return stem.startswith("test_") or stem.endswith("_test") or stem == "conftest"


def _test_label(cls: type, files: Mapping[str, str]) -> str:
    """Resolve a top-level module loaded by pytest from a known test file.

    Require unique file origin AND the actual module's class object binding.
    An imported, redefined, shadowed or untracked lookalike cannot use the path.
    """
    mod, qual = _dotted(cls)
    module = sys.modules.get(mod)
    if not qual or "." in qual or "." in mod or type(module) is not types.ModuleType:
        return ""
    path = vars(module).get("__file__")
    if type(path) is not str or vars(module).get(qual) is not cls:
        return ""
    target = files.get(path, "")
    return target + "." + qual if _supported(target, mod) else ""


def _local_body(cls: type, code: CodeType, qual: str) -> bool:
    """A method must use the actual code constant of this unique lexical class."""
    bodies = [
        c for c in code.co_consts if type(c) is CodeType
        and c.co_qualname == qual and c.co_filename == code.co_filename
    ]
    if len(bodies) != 1:
        return False
    members = _DICT.__get__(cls, type)
    for fn in members.values():
        if type(fn) is FunctionType and any(fn.__code__ is c for c in bodies[0].co_consts):
            return True
    return False


def _local_label(
    cls: type, files: Mapping[str, str], frame: FrameType | None, mod: str, qual: str,
) -> str:
    """Authenticate a class local to this active frame, including file and module origin."""
    if type(frame) is not FrameType or "." in mod:
        return ""
    module = sys.modules.get(mod)
    if type(module) is not types.ModuleType or vars(module) is not frame.f_globals:
        return ""
    code = frame.f_code
    path = vars(module).get("__file__")
    if type(path) is not str or path != code.co_filename:
        return ""
    target = files.get(path, "")
    if not _supported(target, mod):
        return ""
    name = qual.removeprefix(code.co_qualname + ".<locals>.")
    if not name.isidentifier() or frame.f_locals.get(name) is not cls:
        return ""
    return target + "." + qual if _local_body(cls, code, qual) else ""


@dataclass(frozen=True, slots=True)
class RuntimeIdentity:
    """One concrete observation of a class object or a test-module class."""

    is_class: bool = False
    class_name: str = ""
    resolution: str = ""
    file_label: str = ""

    def match_class(self, abstract: str) -> bool:
        """Test the outer metaclass and, if available, the argument of type[T]."""
        if self.is_class is not True:
            return False
        if abstract == "builtins.type":
            return True
        if not self.class_name or self.resolution not in {"module", "lexical"}:
            return False
        lhs = abstract.removeprefix("builtins.type[").removesuffix("]")
        return (
            abstract == "builtins.type[" + lhs + "]"
            and (self.class_name.removeprefix("src.") == lhs.removeprefix("src.")
                 or self._local_alias(lhs))
        )

    def _local_alias(self, name: str) -> bool:
        if self.resolution != "lexical" or not self.file_label or name != self.file_label:
            return False
        mod, _, qual = self.class_name.partition(".")
        suffix = "." + qual
        return (
            ".<locals>." in qual and name.endswith(suffix)
            and _supported(name.removesuffix(suffix), mod)
        )


def observe(
    value: object, files: Mapping[str, str], *, frame: FrameType | None = None,
) -> RuntimeIdentity:
    """Use CPython descriptors directly, bypassing spoofed instance __class__."""
    cls = type(value)
    if not any(ancestor is type for ancestor in _MRO.__get__(cls, type)):
        return RuntimeIdentity(file_label=_test_label(cls, files))
    mod, qual = _dotted(value)
    if not mod or not qual:
        return RuntimeIdentity(True)
    module = sys.modules.get(mod)
    if "<locals>" in qual.split("."):
        return RuntimeIdentity(
            True, mod + "." + qual, "lexical", _local_label(value, files, frame, mod, qual),
        )
    elif type(module) is types.ModuleType and vars(module).get(qual) is value:
        level = "module"
    else:
        level = "unresolved"
    return RuntimeIdentity(True, mod + "." + qual, level)
