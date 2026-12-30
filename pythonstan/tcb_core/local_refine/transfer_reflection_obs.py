"""Verify local reflective reads and observation reuse."""

from __future__ import annotations

import ast
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import (
    TYPE_CHECKING,
    TypeAlias,
    TypeGuard,
)

from pythonstan.graph import cfg_model as cfg
from pythonstan.tcb_core import (
    ir_nodes as ir,
    ir_ops as ops,
    protocols as contracts,
)
from pythonstan.tcb_core.lattice import intern_table as ids
from pythonstan.tcb_core.lattice.product_lattice import (
    ProductLatticeVal as _Val,
)
from pythonstan.tcb_core.local_refine import (
    local_state as ls,
)
from pythonstan.tcb_core.local_refine.fixpoint_narrowing import (
    PartitionInputs,
)
from pythonstan.tcb_core.local_refine.local_meta_ai import LocalMetaInterpreter
from pythonstan.tcb_core.local_refine.transfer_calls_bind import _call_parameters
from pythonstan.tcb_core.options import (
    AbstractInterpOptions,
)

if TYPE_CHECKING:
    from pythonstan.tcb_core.local_refine.transfer_engine import (
        AttributeObservations,
        _Flow,
        _PlainLocalClass,
        _Transfer,
    )


_State: TypeAlias = ls.LocalExecState
_Scope: TypeAlias = ir.IRScopeUnit
_Stmt: TypeAlias = ir.IRStmt


_LITERAL_VALUE_KINDS = frozenset(
    (
        ids.AtomKind.CONST_NONE,
        ids.AtomKind.CONST_BOOL,
        ids.AtomKind.CONST_INT,
        ids.AtomKind.CONST_FLOAT,
        ids.AtomKind.CONST_STR,
        ids.AtomKind.CONST_BYTES,
    )
)


def _ordinary_call_value(stmt: _Stmt | None) -> TypeGuard[ir.IRCallStmt]:
    return (
        type(stmt) is ir.IRCallStmt
        and stmt.target is not None
        and stmt.generator_body is None
        and stmt.subscript_delete is None
        and not stmt.func_var.startswith("$opaque_")
    )


def _ordinary_observation_root(flow: _Flow, root: _Stmt | None) -> bool:
    if flow.wide_call_observation:
        return True
    if type(root) is ir.IRLoadAttr:
        return _ordinary_observation_frame(flow, root.stmt_id)
    if flow.guided_reuse is None or flow.attribute_observations is not None:
        return False
    return (
        type(root) is ir.IRLoadSubscr or (flow.ordinary_call_source and _ordinary_call_value(root))
    ) and _ordinary_observation_frame(flow, root.stmt_id)


def _ordinary_observation_frame(flow: _Flow, site: cfg.StmtId) -> bool:
    return (
        flow.descriptor == ids.make_anchor_slot_desc(site)
        and not flow.query.is_truncated
        and not flow.machine.strict_frame
        and flow.machine.resolve_call is None
        and flow.machine.context_factory is None
        and flow.partition_replay is None
        and not flow.stop_at_call_target
        and not flow.stop_after_constructor
        and not flow.source_inventory
    )


def _open_attribute_target(
    value: _Val, intern: ids.SessionInternTable, incomplete: bool, unmodeled_truth: bool
) -> bool:
    if incomplete or value == _Val.bottom():
        return True
    if not unmodeled_truth:
        return False
    # Unknown truth taints prior bindings. A fresh uniform literal remains exact.
    atom = ls._unique_exact(value)
    return atom is None or intern.get_atom(atom).kind not in _LITERAL_VALUE_KINDS


@dataclass(frozen=True, slots=True)
class _LocalReflection:
    receiver: str
    constructor: str
    tag: str
    suffix: str
    prefix: str
    handler: str
    result: str


def _local_reflection(
    body: Sequence[ast.stmt], classes: Mapping[ids.AtomId, _PlainLocalClass]
) -> tuple[_LocalReflection, _Scope] | None:
    match body:
        case [
            ast.Assign(
                targets=[ast.Name(id=receiver)],
                value=ast.Call(func=ast.Name(id=constructor), args=[], keywords=[]),
            ),
            ast.Assign(targets=[ast.Name(id=tag)], value=ast.Constant(value=str() as suffix)),
            ast.Assign(
                targets=[ast.Name(id=handler)],
                value=ast.Call(
                    func=ast.Name(id="getattr"),
                    args=[
                        ast.Name(id=owner),
                        ast.BinOp(
                            left=ast.Constant(value=str() as prefix),
                            op=ast.Add(),
                            right=ast.Name(id=original),
                        ),
                    ],
                    keywords=[],
                ),
            ),
            ast.Assign(
                targets=[ast.Name(id=result)],
                value=ast.Call(func=ast.Name(id=invoked), args=[], keywords=[]),
            ),
        ]:
            names = {receiver, tag, handler, result}
            declared = {item.definition.target_var for item in classes.values()}
            if len(names) != 4 or not names.isdisjoint(declared):
                return None
            if (receiver, tag, handler) != (owner, original, invoked):
                return None
            for proof in classes.values():
                member = proof.methods.get(prefix + suffix)
                if proof.definition.target_var == constructor and member is not None:
                    shape = _LocalReflection(
                        receiver, constructor, tag, suffix, prefix, handler, result
                    )
                    return shape, member
    return None


def _matches_reflection_calls(
    shape: _LocalReflection,
    member: _Scope,
    create: ir.IRCallStmt,
    read: ir.IRCallStmt,
    invoke: ir.IRCallStmt,
    label: ops.IRBinOp,
) -> bool:
    return (
        (create.target, create.func_var) == (shape.receiver, shape.constructor)
        and read.target == shape.handler
        and read.pos_args == ((shape.receiver, False), (label.target, False))
        and (invoke.target, invoke.func_var) == (shape.result, shape.handler)
        and _call_parameters(invoke, member.param_sig, bound=True) is not None
    )


def _isolated_reflection_sibling(
    tail: Sequence[ast.stmt],
    lowered: Sequence[ir.IRStmt],
    classes: Mapping[ids.AtomId, _PlainLocalClass],
) -> bool:
    source = _local_reflection(tail, classes)
    if source is None:
        return False
    shape, member = source
    match lowered:
        case [
            ir.IRCallStmt(pos_args=(), kw_args=()) as create,
            ir.IRAssignConst(lit_kind=ir.LiteralKind.STR) as tag,
            ir.IRAssignConst(lit_kind=ir.LiteralKind.STR) as prefix,
            ops.IRBinOp(op=ops.BinOpKind.ADD) as label,
            ir.IRCallStmt(func_var="getattr", kw_args=()) as read,
            ir.IRCallStmt(pos_args=(), kw_args=()) as invoke,
        ]:
            data = (tag.target, tag.lit_val, prefix.lit_val)
            if data != (shape.tag, shape.suffix, shape.prefix):
                return False
            if (label.left_var, label.right_var) != (prefix.target, tag.target):
                return False
            return _matches_reflection_calls(shape, member, create, read, invoke, label)
    return False


def exec_load_known_attrs(
    machine: _Transfer, state: _State, receiver: _Val, names: tuple[str, ...]
) -> _Val | None:
    if machine.symbols is None or (owner := ls._unique_exact(receiver)) is None:
        return None
    if state.alloc_counts.get(owner) is not ls.AllocCount.ONE:
        return None
    result = _Val.bottom()
    for name in names:
        value = machine._proved_attribute_read(state, receiver, owner, name)
        if value is None:
            return None
        result = result.join(value, machine.norm)
    return result


def exec_proved_attribute_read(
    machine: _Transfer, state: _State, receiver: _Val, owner: ids.AtomId, name: str
) -> _Val | None:
    if machine.intern.get_atom(owner).kind is ids.AtomKind.CLASS:
        return (
            machine._read_exact_attribute(state, receiver, name)
            if machine._literal_member(state, owner, name)
            else None
        )
    proof = machine._known_method(state, owner, name)
    if proof is None:
        return None
    value = machine._read_exact_attribute(state, receiver, name)
    atom = ls._unique_exact(value) if value is not None else None
    expected = ids.AtomDescriptor(ids.AtomKind.BOUND_METHOD, proof[1].qualname, receiver_atom=owner)
    return value if atom is not None and machine.intern.get_atom(atom) == expected else None


def exec_read_exact_attribute(
    machine: _Transfer, state: _State, receiver: _Val, name: str
) -> _Val | None:
    assert machine.symbols is not None
    value, may_throw = LocalMetaInterpreter().resolve_attribute_read(
        receiver, name, state, machine.symbols, machine.intern, machine.norm
    )
    return value if not may_throw and value != _Val.bottom() and value.is_closed_exact() else None


def exec_literal_member(machine: _Transfer, state: _State, owner: ids.AtomId, name: str) -> bool:
    member = state.heap_ver_map.get(ls.FieldSlotKey(owner, "attr", name))
    return not name.startswith("__") and member is not None and machine._literal_support(member[0])


def exec_literal_support(machine: _Transfer, value: _Val) -> bool:
    return (
        value.is_closed_exact()
        and bool(value.v_exact)
        and all(
            machine.intern.get_atom(ids.AtomId(atom)).kind in _LITERAL_VALUE_KINDS
            for atom in value.v_exact
        )
    )


def _observe_subscript_keys(
    observations: AttributeObservations,
    flow: _Flow,
    primary: PartitionInputs,
    subscripts: Mapping[cfg.StmtId, PartitionInputs],
    fixed_proof: bool,
    opts: AbstractInterpOptions,
    intern: ids.SessionInternTable,
    strategy: contracts.PartitionStrategy,
    tag: Callable[
        [
            _State,
            _Scope,
            contracts.PartitionStrategy,
            AbstractInterpOptions,
            ids.SessionInternTable,
            PartitionInputs,
        ],
        str,
    ],
) -> Callable[[cfg.BlockId, _State], PartitionInputs]:
    """Capture alternate subscript keys when the worklist makes its native key decision."""

    def observe(_: cfg.BlockId, state: _State) -> PartitionInputs:
        canonical = "" if fixed_proof else tag(state, flow.scope, strategy, opts, intern, primary)
        for site, inputs in subscripts.items():
            if site not in observations._rejected:
                key = tag(state, flow.scope, strategy, opts, intern, inputs)
                if key != canonical:
                    observations._rejected.add(site)
                elif fixed_proof:
                    observations._matching_subscript_inputs[site] = inputs
        return primary

    return observe
