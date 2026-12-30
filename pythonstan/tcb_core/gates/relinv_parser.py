"""Lexical and syntactic parser for bounded relational loop certificates."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Literal, TypeAlias, cast

from pythonstan.tcb_core.errors import GateRejectedProposalSignal

_IDENTIFIER: Final = re.compile(r"[A-Za-z_]\w*(?:[.:][A-Za-z_]\w*)*")
_QUOTED: Final = r""""(?:[^"\\\n]|\\["'\\nrt])*"|'(?:[^'\\\n]|\\["'\\nrt])*'"""
_TOKEN: Final = re.compile(rf"{_QUOTED}|{_IDENTIFIER.pattern}|&&|\S")
_Reference: TypeAlias = Literal["var", "getattr", "dictget"]


@dataclass(frozen=True, slots=True)
class VarSubClause:
    var_name: str
    allowed_symbols: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class TypeSubClause:
    var_name: str
    allowed_classes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SeqElemSubClause:
    seq_var: str
    allowed_symbols: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AttrElemSubClause:
    base_var: str
    attr_name: str
    allowed_symbols: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DictEntrySubClause:
    dict_var: str
    const_key: str
    val_source_kind: Literal["symbols"] | _Reference
    source_base: str
    source_key: str | None
    symbols: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class DictClosedKeysClause:
    dict_var: str
    closed_keys: frozenset[str]


@dataclass(frozen=True, slots=True)
class IterProgressClause:
    loop_var: str
    tuple_base_var: str
    tuple_attr: str | None
    dict_var: str
    template_kind: Literal["getattr", "dictget"]
    template_obj_var: str


_Relation: TypeAlias = VarSubClause | TypeSubClause | DictEntrySubClause


@dataclass(frozen=True, slots=True)
class GuardedClause:
    pred_var: str
    polarity: bool
    inner: _Relation


DSLClause: TypeAlias = (
    _Relation | SeqElemSubClause | AttrElemSubClause | DictClosedKeysClause | IterProgressClause | GuardedClause
)


@dataclass(frozen=True, slots=True)
class RelInvFormula:
    clauses: tuple[DSLClause, ...]


def _rejected(code: str, detail: str, payload: str) -> GateRejectedProposalSignal:
    return GateRejectedProposalSignal(code, "<dsl>", detail, code, payload)


def _unescape_string(token: str) -> str:
    controls = {"n": "\n", "r": "\r", "t": "\t"}
    return re.sub(r"\\(.)", lambda match: controls.get(match[1], match[1]), token[1:-1])


@dataclass(slots=True)
class _Parser:
    tokens: tuple[str, ...]
    index: int = 0

    def peek(self) -> str:
        return self.tokens[self.index] if self.index < len(self.tokens) else ""

    def consume(self) -> str:
        if not (found := self.peek()):
            raise ValueError
        self.index += 1
        return found

    def require(self, expected: str) -> None:
        if self.consume() != expected:
            raise ValueError

    def identifier(self) -> str:
        if _IDENTIFIER.fullmatch(token := self.consume()) is None:
            raise ValueError
        return token

    def string(self) -> str:
        token = self.consume()
        if len(token) < 2 or token[0] not in {"'", '"'}:
            raise ValueError
        return _unescape_string(token)

    def symbol_token(self) -> str:
        raw = self.string() if self.peek()[:1] in {"'", '"'} else self.identifier()
        if _IDENTIFIER.fullmatch(raw) is None:
            raise ValueError
        return raw

    def _collect_set(self, item_reader: Callable[[], str]) -> tuple[str, ...]:
        self.require("{")
        items: list[str] = []
        while self.peek() != "}":
            items.append(item_reader())
            if self.peek() != ",":
                break
            self.consume()
        self.require("}")
        return tuple(items)

    def symbol_values(self) -> tuple[str, ...]:
        return self._collect_set(self.symbol_token)

    def string_values(self) -> tuple[str, ...]:
        return self._collect_set(self.string)

    def reference(self, loop_var: str | None = None) -> tuple[_Reference, str, str | None]:
        if (operator := self.identifier().lower()) not in {"var", "getattr", "dictget"}:
            raise ValueError
        self.require("(")
        source, key = self.identifier(), None
        if operator != "var":
            self.require(",")
            if loop_var is None:
                key = self.string()
            else:
                self.require(loop_var)
        self.require(")")
        return cast("_Reference", operator), source, key

    def entry(self, name: str) -> DictEntrySubClause:
        key = self.string()
        self.require(",")
        if self.peek() == "{":
            return DictEntrySubClause(name, key, "symbols", "", None, self.symbol_values())
        kind, source, item = self.reference()
        return DictEntrySubClause(name, key, kind, source, item)

    def progress(self, loop_var: str) -> IterProgressClause:
        base, _, attr = self.identifier().partition(".")
        self.require(",")
        dictionary = self.identifier()
        self.require(",")
        kind, source, _ = self.reference(loop_var)
        if kind == "var":
            raise ValueError
        return IterProgressClause(loop_var, base, attr or None, dictionary, kind, source)

    def attr_elem(self, name: str) -> AttrElemSubClause:
        if not (attr_name := self.string()) or not attr_name.isidentifier():
            raise ValueError
        self.require(",")
        return AttrElemSubClause(name, attr_name, self.symbol_values())

    def guarded(self, name: str, polarity: bool, nested: bool) -> GuardedClause:
        if nested or not isinstance(inner := self.clause(guarded=True), (VarSubClause, TypeSubClause, DictEntrySubClause)):
            raise ValueError
        return GuardedClause(name, polarity, inner)

    def _build_clause(self, kind: str, name: str, polarity: bool, nested: bool) -> DSLClause:
        builders: dict[str, Callable[[], DSLClause]] = {
            "VarSub": lambda: VarSubClause(name, self.symbol_values()),
            "TypeSub": lambda: TypeSubClause(name, self.symbol_values()),
            "SeqElemSub": lambda: SeqElemSubClause(name, self.symbol_values()),
            "DictValTypeSub": lambda: SeqElemSubClause(name, self.symbol_values()),
            "AttrElemSub": lambda: self.attr_elem(name),
            "AttrTypeSub": lambda: self.attr_elem(name),
            "DictEntrySub": lambda: self.entry(name),
            "DictClosedKeys": lambda: DictClosedKeysClause(name, frozenset(self.string_values())),
            "IterProgress": lambda: self.progress(name),
            "Guarded": lambda: self.guarded(name, polarity, nested),
        }
        if (builder := builders.get(kind)) is None:
            raise ValueError
        return builder()

    def clause(self, guarded: bool = False) -> DSLClause:
        kind = self.identifier()
        self.require("(")
        if not (polarity := self.peek() not in {"!", "not"}):
            if kind != "Guarded":
                raise ValueError
            self.consume()
        name = self.identifier()
        self.require(",")
        result = self._build_clause(kind, name, polarity, guarded)
        self.require(")")
        return result


def parse_relinv_dsl(dsl_text: str, max_chars: int = 4096) -> RelInvFormula:
    """Decode only the bounded relational certificate grammar."""
    try:
        if len(dsl_text) > max_chars:
            raise ValueError
        parser = _Parser(tuple(_TOKEN.findall(dsl_text)))
        clauses = [parser.clause()]
        while parser.peek():
            if parser.consume() not in {"&&", ";"}:
                raise ValueError
            clauses.append(parser.clause())
        return RelInvFormula(tuple(clauses))
    except ValueError:
        raise _rejected("DSL_PARSE_ERROR", "Invalid RelInv-DSL syntax", dsl_text[:200]) from None
