"""Immutable options and validation for pointer analysis and local interpretation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class ContextPolicyKind(Enum):
    """Call-context sensitivity strategies."""

    INSENSITIVE = "0-cfa"
    CALL_1 = "1-cfa"
    CALL_2 = "2-cfa"
    CALL_3 = "3-cfa"
    OBJ_1 = "1-obj"
    OBJ_2 = "2-obj"
    OBJ_3 = "3-obj"
    TYPE_1 = "1-type"
    TYPE_2 = "2-type"
    TYPE_3 = "3-type"
    RECEIVER_1 = "1-rcv"
    RECEIVER_2 = "2-rcv"
    RECEIVER_3 = "3-rcv"
    PARAM_1 = "1-param"
    PARAM_2 = "2-param"
    PARAM_3 = "3-param"
    HYBRID_CALL1_OBJ1 = "1c1o"
    HYBRID_CALL2_OBJ1 = "2c1o"
    HYBRID_CALL1_OBJ2 = "1c2o"
    SELECTIVE_1OBJ_INIT = "selective-1obj-init"


class ContainerSensitivityMode(Enum):
    """Partitioning of global container slots."""

    COARSE_ELEM = "coarse_elem"
    TUPLE_EXACT_DICT_CONST = "tuple_exact_dict_const"
    FULL_INDEX_AND_IDENTITY_KEY = "full_index_and_identity_key"


class KeywordContextMode(Enum):
    """Sensitivity to keyword signatures at calls."""

    NONE = "none"
    RECEIVER_KEY_V1 = "receiver_key_v1"


class MRODescriptorMode(Enum):
    """Class attribute and descriptor resolution precision."""

    DISABLED = "disabled"
    C3_MRO_ONLY = "c3_mro_only"
    FULL_C3_AND_DESCRIPTORS = "full_c3_and_descriptors"


class StdlibSummaryTier(Enum):
    """Standard-library summary sources."""

    MINIMAL_BUILTINS = "minimal_builtins"
    TIER1_CORE_STDLIB = "tier1_core_stdlib"
    TIER2_WITH_STUBS = "tier2_with_stubs"


class EntryPointDiscoveryMode(Enum):
    """Kinds of project entry points to discover."""

    MODULE_TOP_ONLY = "module_top_only"
    PUBLIC_API_AND_MAIN = "public_api_and_main"
    FRAMEWORK_AWARE_ROOTS = "framework_aware_roots"


class WorklistSchedulePolicy(Enum):
    """Ordering for pending global constraints."""

    FIFO = "fifo"
    LIFO_SCC_PRIORITY = "lifo_scc_priority"
    CONSUMER_FAIR = "consumer_fair"


class ScalarDomainLevel(Enum):
    """Scalar precision in local abstract states."""

    ATOMS_ONLY = "atoms_only"
    BOUNDED_CONSTS = "bounded_consts"
    CONSTS_PLUS_INTERVAL_AND_STR_PATTERN = "consts_plus_interval_and_str_pattern"


class ContainerDomainLevel(Enum):
    """Container precision in local abstract states."""

    HEAP_SLOTS_ONLY = "heap_slots_only"
    EXACT_TUPLE_AND_DICT_PARTS = "exact_tuple_and_dict_parts"
    FULL_VIEWS_AND_ITERATORS = "full_views_and_iterators"


class TracePartitionMode(Enum):
    """Selection of partitions for local traces."""

    UNPARTITIONED = "unpartitioned"
    HEURISTIC_FIXED = "heuristic_fixed"
    GALOIS_STRAT_GUIDED = "galois_strat_guided"
    UNIFORM_FULL = "uniform_full"


class InterprocSliceMode(Enum):
    """Treatment of calls across scopes in a local slice."""

    ROOT_SCOPE_ONLY = "root_scope_only"
    BOTTOM_UP_SUMMARIES = "bottom_up_summaries"
    BOUNDED_INLINE_PLUS_SUMMARIES = "bounded_inline_plus_summaries"


class ExceptionPrecisionMode(Enum):
    """Precision of exception-handler selection."""

    COARSE_CATCH_ALL = "coarse_catch_all"
    TYPED_MRO_EXCEPTION_ROUTING = "typed_mro_exception_routing"


@dataclass(frozen=True, slots=True)
class MethodContextRule:
    """Override the context policy for a matching source method."""

    module: str
    qualname: str
    policy: ContextPolicyKind

    def __post_init__(self) -> None:
        _require_type("module", self.module, str)
        _require_type("qualname", self.qualname, str)
        _require_type("policy", self.policy, ContextPolicyKind)
        if not self.module.strip() or not self.qualname.strip():
            raise ValueError("module and qualname must be nonblank method selectors")


class SemanticRole(Enum):
    """Scheduling advice, with no authority to certify or withdraw a fact."""

    WRAPPER = "WRAPPER_DECORATOR"
    BUILDER = "BUILDER_INIT"
    HUB = "PROVENANCE_HUB"
    ROUTER = "DISPATCH_ROUTER"
    SINK = "COLD_SINK"


class ContractKind(Enum):
    """The verifier authenticates symbols, reconstructs evidence and checks the frame."""

    MAP = "InterMethodDictMap"
    FIELD = "AttrTypeEnvelope"
    ENVELOPE = "ClassEnvelope"
    PREFIX = "AttrPrefixDispatch"
    NORMAL = "OnNormalReturn"
    TUPLE = "TupleElements"
    SENTINEL = "CallerSentinel"
    PROPERTY = "PropertyInvocation"
    FINITE_METHOD = "FiniteMethod"
    METHOD_EVENT = "MemberDispatch"
    ACCESS_EVENT = "AccessProtocol"
    FAMILY_EVENT = "InheritedReceiver"
    PROPERTY_EVENT = "OrderedPropertyUse"
    FALLBACK_EVENT = "ConditionalAttributeHook"
    NESTED_EVENT = "NestedReceiver"
    ROLE_EVENT = "ReceiverSketch"
    REFLECT_EVENT = "NamedInvocation"
    CHAIN_EVENT = "ProducerPath"


def _label(value: str) -> bool:
    return type(value) is str and 0 < len(value) <= 512 and value.isprintable()


@dataclass(frozen=True, slots=True)
class ContractQuery:
    """Opaque names only. These are requests to check statements in the current project."""

    scope: str
    kind: ContractKind
    subject: str
    members: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if type(self.kind) is not ContractKind or not _label(self.subject) or not _label(self.scope):
            raise ValueError("Invalid contract metadata")
        # Receiver-family and nested gates both require an atomic row. The
        # family verifier's 48-member cap still applies to exhaustive scans.
        limit = {ContractKind.NESTED_EVENT: 32, ContractKind.FAMILY_EVENT: 48}.get(self.kind, 16)
        if type(self.members) is not tuple or len(self.members) > limit or not all(map(_label, self.members)):
            raise ValueError("Invalid symbol list")
        if len(set(self.members)) != len(self.members):
            raise ValueError("Duplicate symbols")


def _validate_roles(roles: tuple[tuple[str, SemanticRole], ...]) -> None:
    if type(roles) is not tuple or len(roles) > 100_000:
        raise ValueError("Invalid role table")
    seen: set[str] = set()
    for row in roles:
        if type(row) is not tuple or len(row) != 2:
            raise ValueError("Invalid role entry")
        key, role = row
        if not _label(key) or key in seen or type(role) is not SemanticRole:
            raise ValueError("Invalid role or scope")
        seen.add(key)


@dataclass(frozen=True, slots=True)
class FixpointPlan:
    """Enable deterministic verification with optional semantic requests and routing."""

    roles: tuple[tuple[str, SemanticRole], ...] = ()
    queries: tuple[ContractQuery, ...] = ()
    stage_one: bool = True
    split_provenance: bool = True
    callable_support: bool = False
    enumerate_callable_fields: bool = False
    package_classes: bool = False
    enumerate_property_calls: bool = False
    decorated_seeds: bool = False
    finite_root: str | None = None
    enumerate_finite_methods: bool = False
    independent_stages: bool = False
    positive_events: bool = False
    conditional_events: bool = False
    operator_checks: int = 0
    operator_priority: tuple[int, ...] = ()
    demand_property_calls: bool = False
    contributed_descriptors: bool = False
    enumerate_alias_uses: bool = False
    # An optional independent positive pass. It may add weak events only.
    open_expansion: tuple[ContractQuery, ...] = ()

    def __post_init__(self) -> None:
        _validate_roles(self.roles)
        budget = self.operator_checks
        ids = self.operator_priority
        if type(budget) is not int or budget < 0 or budget > 256:
            raise ValueError("Invalid operator budget")
        if (type(ids) is not tuple or len(ids) > 4096 or
                any(type(i) is not int or not 0 <= i < (1 << 63) for i in ids) or
                len(set(ids)) != len(ids) or (ids and not budget)):
            raise ValueError("Invalid operator directions")
        if budget and not (self.independent_stages and self.stage_one and
                           self.positive_events and self.split_provenance):
            raise ValueError("Operator checking requires split positive verification")
        self._validate_descriptors()
        self._validate_expansion()
        if type(self.positive_events) is not bool:
            raise ValueError("Invalid positive call plan")
        if type(self.conditional_events) is not bool or (self.conditional_events and not self.positive_events):
            raise ValueError("Invalid terminal event plan")
        if type(self.contributed_descriptors) is not bool or (
            self.contributed_descriptors and not self.conditional_events
        ):
            raise ValueError("Contributed descriptor reads require conditional events")
        if type(self.demand_property_calls) is not bool or (
            self.demand_property_calls
            and not (self.independent_stages and self.stage_one and self.positive_events)
        ):
            raise ValueError("Demand transfer requires the native positive first stage")
        if type(self.independent_stages) is not bool:
            raise ValueError("Invalid verification controls")
        if self.independent_stages and not self.stage_one and self.queries:
            raise ValueError("The isolated unverified tier takes no claims")
        self._validate_finite()
        if type(self.queries) is not tuple or len(self.queries) > 100_000:
            raise ValueError("Invalid contract queue")
        if any(type(q) is not ContractQuery for q in self.queries):
            raise ValueError("Expected immutable contract requests")
        if type(self.stage_one) is not bool or type(self.split_provenance) is not bool:
            raise ValueError("Invalid fixpoint policy")

    def _validate_expansion(self) -> None:
        if type(self.enumerate_alias_uses) is not bool:
            raise ValueError("Invalid alias enumeration policy")
        extra = self.open_expansion
        if type(extra) is not tuple or len(extra) > 100_000:
            raise ValueError("Invalid supplemental open queue")
        if extra or self.enumerate_alias_uses:
            if not (self.split_provenance and self.conditional_events and self.demand_property_calls):
                raise ValueError("Enumeration requires split demand verification")
        allowed = {
            ContractKind.METHOD_EVENT, ContractKind.ACCESS_EVENT,
            ContractKind.FAMILY_EVENT, ContractKind.PROPERTY_EVENT,
            ContractKind.NESTED_EVENT, ContractKind.CHAIN_EVENT,
            ContractKind.FALLBACK_EVENT, ContractKind.ROLE_EVENT,
        }
        if any(type(q) is not ContractQuery or q.kind not in allowed for q in extra):
            raise ValueError("Unsupported request in supplemental open queue")

    def _validate_finite(self) -> None:
        if self.finite_root is not None and not _label(self.finite_root):
            raise ValueError("Invalid finite invocation")
        if type(self.enumerate_finite_methods) is not bool or (self.enumerate_finite_methods and not self.finite_root):
            raise ValueError("Invalid finite invocation policy")

    def _validate_descriptors(self) -> None:
        if type(self.decorated_seeds) is not bool:
            raise ValueError("Invalid decorated seed policy")
        if type(self.enumerate_property_calls) is not bool:
            raise ValueError("Invalid property invocation policy")
        if type(self.package_classes) is not bool:
            raise ValueError("Invalid re-export policy")
        if type(self.callable_support) is not bool or type(self.enumerate_callable_fields) is not bool:
            raise ValueError("Invalid callable policy")
        if self.enumerate_callable_fields and not self.callable_support:
            raise ValueError("Field enumeration requires instance-call verification")


@dataclass(frozen=True, slots=True)
class PointerAnalysisOptions:
    """Analysis-wide pointer sensitivity and resource limits."""

    context_policy: ContextPolicyKind = ContextPolicyKind.SELECTIVE_1OBJ_INIT
    method_context_rules: tuple[MethodContextRule, ...] = ()
    heap_context_depth: int = 1
    container_sensitivity: ContainerSensitivityMode = (
        ContainerSensitivityMode.FULL_INDEX_AND_IDENTITY_KEY
    )
    max_tuple_exact_slots: int = 8
    max_dict_exact_keys: int = 32
    enable_dict_identity_keys: bool = True
    keyword_context_mode: KeywordContextMode = KeywordContextMode.RECEIVER_KEY_V1
    mro_and_descriptor_mode: MRODescriptorMode = MRODescriptorMode.FULL_C3_AND_DESCRIPTORS
    stdlib_summary_tier: StdlibSummaryTier = StdlibSummaryTier.TIER2_WITH_STUBS
    entry_point_discovery: EntryPointDiscoveryMode = EntryPointDiscoveryMode.FRAMEWORK_AWARE_ROOTS
    worklist_schedule_policy: WorklistSchedulePolicy = WorklistSchedulePolicy.LIFO_SCC_PRIORITY
    max_const_quotient_k: int = 16
    max_solver_steps: int = 200_000
    fixpoint: FixpointPlan | None = None
    expand_starred_generators: bool = False
    literal_methodcaller: bool = False
    external_library_callers: bool = False
    batch_additive_backfills: bool = False
    enforce_slice_bounds: bool = False
    separate_decorator_returns: bool = False
    include_private_library_callers: bool = False

    def __post_init__(self) -> None:
        validate_pointer_options(self)


@dataclass(frozen=True, slots=True)
class AbstractInterpOptions:
    """Local analysis domains, refinement policy, and resource limits."""

    scalar_domain_level: ScalarDomainLevel = ScalarDomainLevel.CONSTS_PLUS_INTERVAL_AND_STR_PATTERN
    max_const_ints: int = 8
    max_const_strs: int = 12
    container_domain_level: ContainerDomainLevel = ContainerDomainLevel.FULL_VIEWS_AND_ITERATORS
    max_tuple_len_exact: int = 8
    max_tuple_alts: int = 4
    max_dict_parts: int = 24
    range_enum_window: int = 16
    reflective_name_window: int = 8
    enable_branch_refinement: bool = True
    enable_short_circuit_cofactoring: bool = True
    enable_strong_updates: bool = True
    widening_delay: int = 3
    enable_narrowing: bool = True
    narrowing_iterations: int = 2
    trace_partition_mode: TracePartitionMode = TracePartitionMode.GALOIS_STRAT_GUIDED
    max_partitions_per_block: int = 8
    interprocedural_slice_mode: InterprocSliceMode = (
        InterprocSliceMode.BOUNDED_INLINE_PLUS_SUMMARIES
    )
    max_inline_depth: int = 2
    exception_precision_mode: ExceptionPrecisionMode = (
        ExceptionPrecisionMode.TYPED_MRO_EXCEPTION_ROUTING
    )

    def __post_init__(self) -> None:
        validate_ai_options(self)


def _require_type(name: str, value: Enum | str | bool, expected: type[Enum | str | bool]) -> None:
    if type(value) is not expected:
        raise ValueError(f"{name} must have type {expected.__name__}")


def _require_int_range(name: str, value: int, lower: int, upper: int) -> None:
    if type(value) is not int or not lower <= value <= upper:
        raise ValueError(f"{name} must be an int between {lower} and {upper} inclusive")


def _validate_method_rules(rules: tuple[MethodContextRule, ...]) -> None:
    if type(rules) is not tuple or not all(type(rule) is MethodContextRule for rule in rules):
        raise ValueError("method_context_rules must be a tuple of MethodContextRule entries")


def validate_pointer_options(opts: PointerAnalysisOptions) -> None:
    """Reject invalid types or out-of-range pointer analysis settings."""
    _require_type("context_policy", opts.context_policy, ContextPolicyKind)
    _validate_method_rules(opts.method_context_rules)
    _require_type("expand_starred_generators", opts.expand_starred_generators, bool)
    _require_type("literal_methodcaller", opts.literal_methodcaller, bool)
    _require_type("external_library_callers", opts.external_library_callers, bool)
    _require_type("include_private_library_callers", opts.include_private_library_callers, bool)
    _require_type("batch_additive_backfills", opts.batch_additive_backfills, bool)
    _require_type("enforce_slice_bounds", opts.enforce_slice_bounds, bool)
    _require_type("separate_decorator_returns", opts.separate_decorator_returns, bool)
    if opts.fixpoint is not None and type(opts.fixpoint) is not FixpointPlan:
        raise ValueError("Invalid fixpoint plan")
    _require_type("container_sensitivity", opts.container_sensitivity, ContainerSensitivityMode)
    _require_type("enable_dict_identity_keys", opts.enable_dict_identity_keys, bool)
    _require_type("keyword_context_mode", opts.keyword_context_mode, KeywordContextMode)
    _require_type("mro_and_descriptor_mode", opts.mro_and_descriptor_mode, MRODescriptorMode)
    _require_type("stdlib_summary_tier", opts.stdlib_summary_tier, StdlibSummaryTier)
    _require_type("entry_point_discovery", opts.entry_point_discovery, EntryPointDiscoveryMode)
    _require_type("worklist_schedule_policy", opts.worklist_schedule_policy, WorklistSchedulePolicy)
    _require_int_range("heap_context_depth", opts.heap_context_depth, 0, 2)
    _require_int_range("max_tuple_exact_slots", opts.max_tuple_exact_slots, 1, 32)
    _require_int_range("max_dict_exact_keys", opts.max_dict_exact_keys, 1, 128)
    _require_int_range("max_const_quotient_k", opts.max_const_quotient_k, 2, 64)
    _require_int_range("max_solver_steps", opts.max_solver_steps, 1_000, 2_000_000)


def validate_ai_options(opts: AbstractInterpOptions) -> None:
    """Reject invalid types or out-of-range local interpretation settings."""
    _require_type("scalar_domain_level", opts.scalar_domain_level, ScalarDomainLevel)
    _require_type("container_domain_level", opts.container_domain_level, ContainerDomainLevel)
    _require_type("enable_branch_refinement", opts.enable_branch_refinement, bool)
    _require_type("enable_short_circuit_cofactoring", opts.enable_short_circuit_cofactoring, bool)
    _require_type("enable_strong_updates", opts.enable_strong_updates, bool)
    _require_type("enable_narrowing", opts.enable_narrowing, bool)
    _require_type("trace_partition_mode", opts.trace_partition_mode, TracePartitionMode)
    _require_type("interprocedural_slice_mode", opts.interprocedural_slice_mode, InterprocSliceMode)
    _require_type("exception_precision_mode", opts.exception_precision_mode, ExceptionPrecisionMode)
    _require_int_range("max_const_ints", opts.max_const_ints, 1, 32)
    _require_int_range("max_const_strs", opts.max_const_strs, 1, 64)
    _require_int_range("max_tuple_len_exact", opts.max_tuple_len_exact, 1, 32)
    _require_int_range("max_tuple_alts", opts.max_tuple_alts, 1, 16)
    _require_int_range("max_dict_parts", opts.max_dict_parts, 1, 64)
    _require_int_range("range_enum_window", opts.range_enum_window, 1, 64)
    _require_int_range("reflective_name_window", opts.reflective_name_window, 1, 32)
    _require_int_range("widening_delay", opts.widening_delay, 1, 16)
    _require_int_range("narrowing_iterations", opts.narrowing_iterations, 0, 8)
    _require_int_range("max_partitions_per_block", opts.max_partitions_per_block, 1, 32)
    _require_int_range("max_inline_depth", opts.max_inline_depth, 0, 5)
