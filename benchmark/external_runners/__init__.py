"""Isolated external static-analysis baseline runners for DyPyBench and PyDySem."""

from __future__ import annotations

ALL_CALLGRAPH_TOOLS: tuple[str, ...] = ("pycg2", "jarvis", "pysa", "poto")
ALL_TYPE_TOOLS: tuple[str, ...] = ("pytype", "pyright", "pyre")
ALL_EXTERNAL_TOOLS: tuple[str, ...] = (*ALL_CALLGRAPH_TOOLS, *ALL_TYPE_TOOLS)

__all__ = [
    "ALL_CALLGRAPH_TOOLS",
    "ALL_EXTERNAL_TOOLS",
    "ALL_TYPE_TOOLS",
]
