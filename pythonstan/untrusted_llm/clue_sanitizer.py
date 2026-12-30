"""Normalize untrusted text before it can reach a proposal generator."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final

from pythonstan.frontend.clue_extractor import UntrustedClueBundle

QUALNAME_REGEX: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_.]*(?::[A-Za-z_][A-Za-z0-9_.]*)?$"
)
_CONTROL_CHARS: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f]")
_NAME_SEPARATORS: Final[re.Pattern[str]] = re.compile(r"[._:]")
_DIRECTIVE_PHRASES: Final = frozenset(
    {
        "disregardpreviousinstructions",
        "ignoreallinstructions",
        "ignorepreviousinstructions",
        "ignoresystemprompt",
        "overridesystemprompt",
        "revealsystemprompt",
    }
)


@dataclass(frozen=True, slots=True)
class SanitizedCluePack:
    """Immutable pairs of clue keys and their cleaned literal values."""

    type_clues: tuple[tuple[str, str], ...]
    config_clues: tuple[tuple[str, str], ...]


def validate_qualname_format(candidate: str) -> bool:
    """Accept a bounded identifier and reject directive text in name form.

    Args:
        candidate: A proposed qualified symbol name.

    Returns:
        Whether the full text is a qualified name allowed for further validation.
    """
    if not 1 <= len(candidate) <= 256 or QUALNAME_REGEX.fullmatch(candidate) is None:
        return False
    compact = _NAME_SEPARATORS.sub("", candidate.casefold())
    return all(phrase not in compact for phrase in _DIRECTIVE_PHRASES)


def sanitize_clue_bundle(
    bundle: UntrustedClueBundle, max_literal_len: int = 256
) -> SanitizedCluePack:
    """Strip ASCII controls and cap clue values without changing source clues.

    Args:
        bundle: Raw text and provenance extracted from an input project.
        max_literal_len: Maximum retained characters in each value, clamped to zero.

    Returns:
        Cleaned type and config pairs in the input order.
    """
    limit = max(0, max_literal_len)
    type_clues = tuple(
        (
            _CONTROL_CHARS.sub(
                "", f"{clue.module_qualname}:{clue.scope_qualname}.{clue.target_name}"
            ),
            _CONTROL_CHARS.sub("", clue.raw_annotation_str)[:limit],
        )
        for clue in bundle.type_hints
    )
    config_clues = tuple(
        (_CONTROL_CHARS.sub("", clue.key_path), _CONTROL_CHARS.sub("", clue.literal_value)[:limit])
        for clue in bundle.config_entries
    )
    return SanitizedCluePack(type_clues, config_clues)


_NON_SYMBOL_BOOLS: Final = frozenset(
    {"true", "false", "none", "yes", "no", "utf-8", "mit", "bsd", "apache-2.0"}
)
_NON_SYMBOL_KEY_PREFIXES: Final = (
    "testenv",
    "tool.coverage",
    "coverage:",
    "tool.hatch",
    "tool.ruff",
    "tool.mypy",
    "tool.black",
    "tool.isort",
    "tool.flake8",
    "flake8",
    "pytest",
    "tool:pytest",
    "tool.pytest",
    "project.urls",
    "project.name",
    "project.version",
    "project.description",
    "project.readme",
    "project.license",
    "project.requires-python",
    "project.keywords",
    "project.optional-dependencies",
    "project.dynamic",
    "ci.",
    "repos[",
    "python.install",
    "metadata.",
    "options.zip_safe",
    "options.include_package_data",
    "options.python_requires",
    "options.packages",
    "bdist_wheel",
    "sdist",
    "build-system",
)


def is_clean_symbol_config_clue(key: str, val: str) -> bool:
    """Keep plausible Python symbol/module/backend config clues; drop build/CI/HTML noise."""
    v = val.strip()
    if not v or v.lower() in _NON_SYMBOL_BOOLS:
        return False
    if any(tok in v for tok in ("://", "<", ">", "--", "{", "}", "\n", " ", "/")):
        return False
    if key.lower().startswith(_NON_SYMBOL_KEY_PREFIXES):
        return False
    return validate_qualname_format(v)
