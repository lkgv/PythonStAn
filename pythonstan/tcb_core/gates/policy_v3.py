"""Version 3 recovery. Decode decisions into trusted scope strategies, never into values."""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from enum import Enum

from pythonstan.tcb_core.gates.sound_abstraction_gate import SoundAbstractionGate
from pythonstan.tcb_core.protocols import PartitionStrategy, SliceTelemetryDTO


class Role(Enum):
    BUILDER = "builder"
    ROUTER = "router"
    WRAPPER = "wrapper"
    LOOP = "loop"
    SINK = "sink"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class ScopeStrategySpec:
    partition: PartitionStrategy
    key_depth: int
    loop_steps: int
    context_bits: int


def admit_policy(value: object) -> ScopeStrategySpec:
    """An unrecognized value yields the default. There is no field for a claimed atom."""
    try:
        role = Role(value) if type(value) is str else Role.OTHER
    except ValueError:
        role = Role.OTHER
    table = {
        Role.BUILDER: ("1-RecvCls", 1, 1, 1),
        Role.ROUTER: ("1-RecvCls+ConstKey", 2, 2, 1),
        Role.WRAPPER: ("ArgOrigin", 0, 1, 1),
        Role.LOOP: ("ConstKey", 2, 8, 0),
        Role.SINK: ("0-Insensitive", 0, 0, 0),
        Role.OTHER: ("1-CallSite", 0, 1, 0),
    }
    mode, depth, loops, bits = table[role]
    return ScopeStrategySpec(
        SoundAbstractionGate().validate_initial_strategy(mode), depth, loops, bits
    )


def unary_return(node: ast.AST) -> str | None:
    """Normal-result type of the indexed function body, not a prediction for a dynamic callee."""
    if not isinstance(node, ast.FunctionDef) or node.decorator_list:
        return None
    body = node.body
    if (
        len(body) > 1
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        body = body[1:]
    if len(body) != 1 or not isinstance(body[0], ast.Return):
        return None
    val = body[0].value
    if val is None:
        return "NoneType"
    if isinstance(val, ast.Constant) and type(val.value) in (str, int, bool, type(None)):
        return type(val.value).__name__
    return None


class PolicyAdvisor:
    """Native solver adapter. V3 consumes the partition axis. Additional axes stay explicit."""

    def __init__(self, roles: dict[str, str]):
        self.roles = roles
        self.counts = Counter()

    def select_strategy(self, telemetry: SliceTelemetryDTO) -> PartitionStrategy:
        which = telemetry.hotspot_qualname.replace(":", ".")
        role = self.roles.get(which)
        if role is None:
            self.counts["fallback"] += 1
            role = "router" if telemetry.const_str_arg_ratio > 0 else "other"
        strat = admit_policy(role).partition
        if telemetry.current_state_count >= telemetry.state_budget:
            strat = SoundAbstractionGate().coarsen_on_watchdog(strat)
        self.counts[strat.value] += 1
        return strat
