"""Truth tables for bounded context recurrences and local option boundaries."""

from __future__ import annotations

from dataclasses import replace

import pytest

from pythonstan.graph.cfg_model import ScopeId, SourceSpan, StmtId
from pythonstan.tcb_core.global_base.context_selector import ContextId, ContextSelector
from pythonstan.tcb_core.ir_nodes import (
    IRCallStmt,
    IRCopyVar,
    IRFuncDef,
    IRReturnStmt,
    IRScopeUnit,
    IRStmt,
    IRYieldStmt,
    ParamSigSpec,
    ScopeKind,
)
from pythonstan.tcb_core.lattice.intern_table import (
    NONE_ATOM_ID,
    AtomDescriptor,
    AtomId,
    AtomKind,
    SessionInternTable,
)
from pythonstan.tcb_core.options import (
    ContextPolicyKind,
    KeywordContextMode,
    MethodContextRule,
    PointerAnalysisOptions,
)

Policy = ContextPolicyKind
_SPAN = SourceSpan("pkg/api.py", 1, 0)


def _scope(
    name: str = "Box.run",
    body: tuple[IRStmt, ...] = (),
    *,
    number: int = 1,
    module: str = "pkg.api",
    kwargs: bool = False,
    kind: ScopeKind = ScopeKind.FUNCTION,
) -> IRScopeUnit:
    signature = (
        ParamSigSpec((), (), None, (), "options" if kwargs else None, ())
        if kind is ScopeKind.FUNCTION
        else None
    )
    return IRScopeUnit(
        ScopeId(number),
        None,
        kind,
        f"{module}.{name}",
        module,
        _SPAN.file_path,
        signature,
        body,
        frozenset(),
        frozenset(),
        (),
        (),
    )


def _obj(
    intern: SessionInternTable, instance: str, allocation: int | None, cls: str | None = "pkg.Box"
) -> AtomId:
    return intern.intern_atom(
        AtomDescriptor(
            AtomKind.INSTANCE,
            instance,
            None if allocation is None else StmtId(allocation),
            cls,
        )
    )


def _selector(
    intern: SessionInternTable, policy: ContextPolicyKind, *, heap_context_depth: int = 1
) -> ContextSelector:
    return ContextSelector(
        PointerAnalysisOptions(context_policy=policy, heap_context_depth=heap_context_depth), intern
    )


Lane = tuple[ContextPolicyKind, int]
_MATRIX: tuple[tuple[ContextPolicyKind, tuple[Lane, ...]], ...] = (
    (Policy.INSENSITIVE, ()),
    (Policy.CALL_1, ((Policy.CALL_1, 1),)),
    (Policy.CALL_2, ((Policy.CALL_1, 2),)),
    (Policy.CALL_3, ((Policy.CALL_1, 3),)),
    (Policy.OBJ_1, ((Policy.OBJ_1, 1),)),
    (Policy.OBJ_2, ((Policy.OBJ_1, 2),)),
    (Policy.OBJ_3, ((Policy.OBJ_1, 3),)),
    (Policy.TYPE_1, ((Policy.TYPE_1, 1),)),
    (Policy.TYPE_2, ((Policy.TYPE_1, 2),)),
    (Policy.TYPE_3, ((Policy.TYPE_1, 3),)),
    (Policy.RECEIVER_1, ((Policy.RECEIVER_1, 1),)),
    (Policy.RECEIVER_2, ((Policy.RECEIVER_1, 2),)),
    (Policy.RECEIVER_3, ((Policy.RECEIVER_1, 3),)),
    (Policy.PARAM_1, ((Policy.PARAM_1, 1),)),
    (Policy.PARAM_2, ((Policy.PARAM_1, 2),)),
    (Policy.PARAM_3, ((Policy.PARAM_1, 3),)),
    (Policy.HYBRID_CALL1_OBJ1, ((Policy.CALL_1, 1), (Policy.OBJ_1, 1))),
    (Policy.HYBRID_CALL2_OBJ1, ((Policy.CALL_1, 2), (Policy.OBJ_1, 1))),
    (Policy.HYBRID_CALL1_OBJ2, ((Policy.CALL_1, 1), (Policy.OBJ_1, 2))),
    (Policy.SELECTIVE_1OBJ_INIT, ((Policy.CALL_1, 1),)),
)


@pytest.mark.parametrize(("policy", "lanes"), _MATRIX, ids=[p.value for p, _ in _MATRIX])
def test_exact_suffix_for_all_policies(policy: ContextPolicyKind, lanes: tuple[Lane, ...]) -> None:
    assert {item[0] for item in _MATRIX} == set(ContextPolicyKind)
    intern = SessionInternTable()
    selector = _selector(intern, policy)
    scope = _scope("factory", (IRYieldStmt(StmtId(99), _SPAN, None, "item"),))
    left = _obj(intern, "first_factory_result", 30)
    right = _obj(intern, "second_factory_result", 31, "pkg.Other")
    events = tuple(
        (StmtId(site), receiver, arg)
        for site, receiver, arg in (
            (11, left, left),
            (17, right, left),
            (11, right, right),
            (17, left, right),
        )
    )
    context = selector.root_context()
    for index, (site, receiver, arg) in enumerate(events):
        context = selector.select_call_context(context, site, scope, receiver, arg, ())
        expected: list[int] = []
        for single, depth in lanes:
            reference = _selector(intern, single)
            for prev_site, prev_receiver, prev_arg in events[max(0, index + 1 - depth) : index + 1]:
                seed = reference.select_call_context(
                    reference.root_context(), prev_site, scope, prev_receiver, prev_arg, ()
                )
                (token,) = intern.get_context(seed)
                expected.append(token)
        assert intern.get_context(context) == tuple(expected)
        assert context == intern.intern_context(tuple(expected))


@pytest.mark.parametrize(
    ("policy", "split_for"),
    (
        (Policy.CALL_1, "site"),
        (Policy.OBJ_1, "instance"),
        (Policy.TYPE_1, "class"),
        (Policy.RECEIVER_1, "allocation"),
        (Policy.PARAM_1, "argument"),
    ),
)
def test_independent_seed_meaning(policy: ContextPolicyKind, split_for: str) -> None:
    intern = SessionInternTable()
    scope = _scope()
    selector = _selector(intern, policy)
    left = _obj(intern, "factory_left", 31)
    other_clone = _obj(intern, "factory_right", 31)
    other_site = _obj(intern, "elsewhere", 32)
    other_class = _obj(intern, "same_site_other_class", 31, "pkg.Other")

    def select(site: int, receiver: AtomId, first: AtomId = NONE_ATOM_ID) -> ContextId:
        return selector.select_call_context(
            selector.root_context(), StmtId(site), scope, receiver, first, ()
        )

    ref = select(101, left)
    assert (ref != select(102, left)) == (split_for == "site")
    assert (ref != select(101, other_clone)) == (split_for == "instance")
    assert (ref != select(101, other_site)) == (split_for in {"instance", "allocation"})
    assert (ref != select(101, other_class)) == (split_for in {"instance", "class"})
    assert (ref != select(101, left, AtomId(1))) == (split_for == "argument")


@pytest.mark.parametrize("policy", (Policy.OBJ_2, Policy.TYPE_2, Policy.RECEIVER_2))
def test_nonmethod_uses_call_site_fallback(policy: ContextPolicyKind) -> None:
    intern = SessionInternTable()
    selector = _selector(intern, policy)
    scope = _scope()
    one = selector.select_call_context(selector.root_context(), StmtId(1), scope, None, None, ())
    two = selector.select_call_context(selector.root_context(), StmtId(2), scope, None, None, ())
    assert one != two
    assert len(intern.get_context(one)) == len(intern.get_context(two)) == 1
    receiver = _obj(intern, "missing_allocation", None, None)
    with_receiver = selector.select_call_context(
        selector.root_context(), StmtId(1), scope, receiver, None, ()
    )
    assert (one == with_receiver) == (policy is Policy.RECEIVER_2)


def test_missing_param_and_hybrid_receiver_keep_available_history() -> None:
    intern = SessionInternTable()
    scope = _scope()
    receiver = _obj(intern, "receiver", 32)
    param = _selector(intern, Policy.PARAM_2)
    none = param.select_call_context(param.root_context(), StmtId(1), scope, None, AtomId(0), ())
    assert none != param.root_context()
    assert param.select_call_context(none, StmtId(2), scope, None, None, ()) == none

    hybrid = _selector(intern, Policy.HYBRID_CALL2_OBJ1)
    leaf = hybrid.select_call_context(hybrid.root_context(), StmtId(1), scope, None, None, ())
    assert len(intern.get_context(leaf)) == 1
    bound = hybrid.select_call_context(leaf, StmtId(2), scope, receiver, None, ())
    unbound = hybrid.select_call_context(bound, StmtId(3), scope, None, None, ())
    assert len(intern.get_context(bound)) == len(intern.get_context(unbound)) == 3
    assert intern.get_context(bound)[-1] == intern.get_context(unbound)[-1]


def test_exact_override_glob_caches_and_global_fallback() -> None:
    intern = SessionInternTable()
    opts = PointerAnalysisOptions(
        context_policy=Policy.INSENSITIVE,
        method_context_rules=(
            MethodContextRule("pkg.*", "pkg.*.Box.*", Policy.CALL_2),
            MethodContextRule("pkg.api", "pkg.api.Box.run", Policy.OBJ_1),
            MethodContextRule("pkg.api", "pkg.api.Box.[sw]*", Policy.TYPE_1),
        ),
    )
    selector = ContextSelector(opts, intern)
    receiver = _obj(intern, "obj", 12)
    root = selector.root_context()

    def select(scope: IRScopeUnit, site: int) -> ContextId:
        return selector.select_call_context(root, StmtId(site), scope, receiver, None, ())

    assert select(_scope(), 1) == select(_scope(), 2) != root
    assert select(_scope("Box.work"), 1) != select(_scope("Box.work"), 2)
    assert select(_scope(module="outside.api"), 1) == root
    assert select(_scope("Free.run"), 1) == root


@pytest.mark.parametrize("hook", ("__init__", "__new__", "__post_init__", "__enter__"))
def test_selective_constructor_and_enter_hook_priorities(hook: str) -> None:
    intern = SessionInternTable()
    selector = _selector(intern, Policy.SELECTIVE_1OBJ_INIT)
    receiver = _obj(intern, "receiver", 38)
    clone = _obj(intern, "receiver_clone", 39)
    root = selector.root_context()
    scope = _scope(f"Box.{hook}")
    one = selector.select_call_context(root, StmtId(1), scope, receiver, None, ())
    assert one == selector.select_call_context(root, StmtId(2), scope, receiver, None, ())
    assert one != selector.select_call_context(root, StmtId(1), scope, clone, None, ())
    assert selector.select_call_context(root, StmtId(1), scope, None, None, ()) == root


@pytest.mark.parametrize("style", ("direct", "copy", "unrelated", "yield", "async", "class"))
def test_selective_factory_signature_and_body(style: str) -> None:
    intern = SessionInternTable()
    selector = _selector(intern, Policy.SELECTIVE_1OBJ_INIT)
    child = IRFuncDef(StmtId(31), _SPAN, "nested", ScopeId(2), False, False)
    parent = _scope(
        "module",
        (IRFuncDef(StmtId(10), _SPAN, "async_factory", ScopeId(3), True, False), child),
        kind=ScopeKind.MODULE,
    )
    selector.register_scope(parent)
    bodies: dict[str, tuple[IRStmt, ...]] = {
        "direct": (child, IRReturnStmt(StmtId(32), _SPAN, "nested")),
        "copy": (
            child,
            IRCopyVar(StmtId(32), _SPAN, "alias", "nested"),
            IRReturnStmt(StmtId(33), _SPAN, "alias"),
        ),
        "unrelated": (
            child,
            IRCopyVar(StmtId(32), _SPAN, "alias", "alias"),
            IRReturnStmt(StmtId(33), _SPAN, "alias"),
        ),
        "yield": (IRYieldStmt(StmtId(32), _SPAN, None, "nested"),),
        "async": (),
        "class": (child, IRReturnStmt(StmtId(32), _SPAN, "nested")),
    }
    factory = _scope(
        "factory",
        bodies[style],
        number=3 if style == "async" else 4,
        kind=ScopeKind.CLASS if style == "class" else ScopeKind.FUNCTION,
    )
    root = selector.root_context()
    left = selector.select_call_context(root, StmtId(11), factory, None, None, ())
    right = selector.select_call_context(root, StmtId(12), factory, None, None, ())
    assert (left != right) == (style not in {"unrelated", "class"})
    assert (left != root) == (style not in {"unrelated", "class"})


@pytest.mark.parametrize(
    ("is_async", "is_generator", "is_coroutine", "expected_policy"),
    (
        (False, False, False, Policy.INSENSITIVE),
        (True, False, False, Policy.CALL_1),
        (False, True, False, Policy.CALL_1),
        (False, False, True, Policy.CALL_1),
    ),
    ids=("regular", "async", "generator", "coroutine-only"),
)
def test_registered_suspension_flags_select_one_call_site(
    is_async: bool, is_generator: bool, is_coroutine: bool, expected_policy: ContextPolicyKind
) -> None:
    intern = SessionInternTable()
    selector = _selector(intern, Policy.SELECTIVE_1OBJ_INIT)
    expected = _selector(intern, expected_policy)
    unpartitioned_heap = _selector(intern, Policy.SELECTIVE_1OBJ_INIT, heap_context_depth=0)
    callee = _scope("resume", number=2)
    definition = IRFuncDef(
        StmtId(40),
        _SPAN,
        "resume",
        callee.scope_id,
        is_async,
        is_generator,
        is_coroutine=is_coroutine,
    )
    module = _scope("module", (definition,), kind=ScopeKind.MODULE)
    root = selector.root_context()
    selector.register_scope(module)
    context = root
    allocation = StmtId(45)
    for site in (StmtId(41), StmtId(42)):
        selected = selector.select_call_context(context, site, callee, None, None, ())
        assert selected == expected.select_call_context(root, site, callee, None, None, ())
        assert selector.select_heap_context(selected, allocation) == selected
        assert unpartitioned_heap.select_heap_context(selected, allocation) == root
        context = selected


@pytest.mark.parametrize(
    ("policy", "wildcard", "exact", "expected_policy"),
    (
        (Policy.INSENSITIVE, None, None, Policy.INSENSITIVE),
        (Policy.SELECTIVE_1OBJ_INIT, Policy.CALL_2, Policy.INSENSITIVE, Policy.INSENSITIVE),
        (Policy.INSENSITIVE, Policy.INSENSITIVE, Policy.CALL_2, Policy.CALL_2),
    ),
    ids=("explicit-root", "exact-zero-beats-wildcard", "exact-two-beats-wildcard"),
)
def test_coroutine_flag_preserves_context_policy_precedence(
    policy: ContextPolicyKind,
    wildcard: ContextPolicyKind | None,
    exact: ContextPolicyKind | None,
    expected_policy: ContextPolicyKind,
) -> None:
    callee = _scope("resume", number=2)
    definition = IRFuncDef(StmtId(40), _SPAN, "resume", callee.scope_id, False, is_coroutine=True)
    module = _scope("module", (definition,), kind=ScopeKind.MODULE)
    intern = SessionInternTable()
    rules = tuple(
        MethodContextRule(callee.module_qualname, name, rule)
        for name, rule in (
            (f"{callee.module_qualname}.*", wildcard),
            (callee.qualname, exact),
        )
        if rule is not None
    )
    selector = ContextSelector(
        PointerAnalysisOptions(context_policy=policy, method_context_rules=rules), intern
    )
    expected = _selector(intern, expected_policy)
    selector.register_scope(module)
    context = prior = selector.root_context()
    for site in (StmtId(41), StmtId(42)):
        context = selector.select_call_context(context, site, callee, None, None, ())
        prior = expected.select_call_context(prior, site, callee, None, None, ())
        assert context == prior


def test_heap_suffix_and_ordered_receiver_keyword_buckets() -> None:
    intern = SessionInternTable()
    scope = _scope(kwargs=True)
    receiver = _obj(intern, "receiver", 31)
    alias_origin = _obj(intern, "same_origin", 31)
    other_origin = _obj(intern, "other_origin", 32)
    default = _selector(intern, Policy.CALL_2)
    baseline = ContextSelector(
        PointerAnalysisOptions(
            context_policy=Policy.CALL_2, keyword_context_mode=KeywordContextMode.NONE
        ),
        intern,
    )
    root = default.root_context()
    keys = ("request", "timeout")
    site = StmtId(101)
    first = default.select_call_context(root, site, scope, receiver, None, ("parent",))

    def select(
        identity: AtomId | None, names: tuple[str, ...], target: IRScopeUnit = scope
    ) -> ContextId:
        return default.select_call_context(first, StmtId(102), target, identity, None, names)

    final = select(receiver, keys)
    tokens = intern.get_context(final)
    assert len(tokens) == 3
    assert final == select(alias_origin, keys)
    assert final != select(other_origin, keys)
    assert final != select(receiver, keys[::-1])
    assert final != select(receiver, ())
    assert select(None, keys) != final
    assert select(None, ("a\x00b", "c")) != select(None, ("a", "b\x00c"))
    expected_plain = baseline.select_call_context(first, StmtId(102), scope, receiver, None, keys)
    assert expected_plain == select(receiver, keys, _scope())
    assert expected_plain == baseline.select_call_context(
        first, StmtId(102), scope, receiver, None, keys[::-1]
    )
    assert len(intern.get_context(expected_plain)) == 2
    same_keys_other_call = default.select_call_context(
        first, StmtId(103), scope, receiver, None, keys
    )
    history, bucket = tokens[:-1], tokens[-1:]
    for depth in range(3):
        heap = _selector(intern, Policy.CALL_2, heap_context_depth=depth)
        previous = heap.select_heap_context(final, StmtId(500))
        assert intern.get_context(previous) == (history[-depth:] + bucket if depth else ())
        assert heap.select_heap_context(final, StmtId(501)) == previous
        other_keys = heap.select_heap_context(select(receiver, keys[::-1]), StmtId(500))
        other_caller = heap.select_heap_context(same_keys_other_call, StmtId(500))
        assert (other_keys != previous) == (depth > 0)
        assert (other_caller != previous) == (depth > 0)
        plain = heap.select_heap_context(expected_plain, StmtId(500))
        assert intern.get_context(plain) == (history[-depth:] if depth else ())
        assert heap.select_heap_context(root, StmtId(500)) == root
    assert intern.const_atom_count() == 0


def test_method_policy_switch_preserves_real_call_seeds_and_ignores_untyped_history() -> None:
    intern = SessionInternTable()
    opts = PointerAnalysisOptions(
        context_policy=Policy.HYBRID_CALL2_OBJ1,
        method_context_rules=(MethodContextRule("pkg.api", "pkg.api.Box.hot", Policy.CALL_3),),
    )
    selector = ContextSelector(opts, intern)
    obj = _obj(intern, "receiver", 31)
    untyped = ContextId(intern.intern_context((1, 2)))
    one = selector.select_call_context(untyped, StmtId(1), _scope(), obj, None, ())
    assert one == selector.select_call_context(
        selector.root_context(), StmtId(1), _scope(), obj, None, ()
    )
    two = selector.select_call_context(one, StmtId(2), _scope(), obj, None, ())
    call_history = intern.get_context(two)[:2]
    hot = _scope("Box.hot", number=2)
    result = selector.select_call_context(two, StmtId(3), hot, obj, None, ())
    assert intern.get_context(result)[:2] == call_history
    assert len(intern.get_context(result)) == 3


def test_scope_registration_preserves_direct_return_sources() -> None:
    intern = SessionInternTable()
    selector = _selector(intern, Policy.CALL_1)
    direct = _scope(
        "forward",
        (
            IRCopyVar(StmtId(41), _SPAN, "alias", "value"),
            IRReturnStmt(StmtId(42), _SPAN, "alias"),
        ),
    )
    direct = replace(
        direct,
        param_sig=ParamSigSpec((), ("value",), None, (), None, ()),
        local_vars=frozenset(("alias", "value")),
    )
    assert selector.register_scope(direct) == ("value", None)
    assert selector.register_scope(replace(direct, global_vars=frozenset(("third_party",)))) == (
        None,
        None,
    )

    allocation = IRCallStmt(StmtId(43), _SPAN, "item", "Resource", (), ())
    factory = _scope("build", (allocation, IRReturnStmt(StmtId(44), _SPAN, "item")), number=2)
    assert selector.register_scope(factory) == (None, allocation.stmt_id)
    assert selector.register_scope(replace(factory, param_sig=direct.param_sig)) == (None, None)
    insensitive_heap = _selector(intern, Policy.CALL_1, heap_context_depth=0)
    assert insensitive_heap.register_scope(factory) == (None, None)
