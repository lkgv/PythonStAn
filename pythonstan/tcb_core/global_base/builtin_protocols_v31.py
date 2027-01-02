"""Immutable builtin dispatch names shared by demand extraction and call views."""

from types import MappingProxyType

PROTOCOLS = MappingProxyType(
    {
        "len": ("__len__",),
        "iter": ("__iter__",),
        "next": ("__next__",),
        "repr": ("__repr__",),
        "bool": ("__bool__", "__len__"),
        "str": ("__str__", "__repr__"),
        "reversed": ("__reversed__",),
        "hash": ("__hash__",),
        "list": ("__iter__",),
        "tuple": ("__iter__",),
        "set": ("__iter__",),
        "dict": ("__iter__",),
        "sorted": ("__iter__",),
        "all": ("__iter__",),
        "any": ("__iter__",),
        "sum": ("__iter__",),
        "enumerate": ("__iter__",),
        "bytes": ("__bytes__",),
        "abs": ("__abs__",),
        "int": ("__int__",),
        "float": ("__float__",),
        "complex": ("__complex__",),
    }
)
