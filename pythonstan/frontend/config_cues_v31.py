"""Bounded, data-only configuration evidence. Cues cannot prove that a target executes."""

from __future__ import annotations

import configparser
import json
import re
import tomllib
from dataclasses import dataclass

import yaml


@dataclass(frozen=True)
class Cue:
    path: str
    label: str
    value: str


def strings(item):
    seen = []
    stack = [("", item)]
    while stack:
        if len(stack) > 256 or len(seen) > 128:
            raise ValueError("nested cue limit")
        name, entry = stack.pop()
        if type(entry) in (list, dict):
            if repeated(entry, seen):
                raise ValueError("alias")
            seen.append(entry)
            parts = entry.items() if type(entry) is dict else enumerate(entry)
            stack.extend((name + "." + str(k), v) for k, v in list(parts)[::-1])
        elif type(entry) is str and 0 < len(entry) <= 160:
            literal = entry.strip()
            if re.fullmatch(r"[\w.:-]+", literal) and len(name) < 160:
                yield name.strip("."), literal


def decode(suffix, body):
    if suffix == ".json":
        return json.loads(body)
    if suffix == ".toml":
        return tomllib.loads(body)
    if suffix in {".yaml", ".yml"}:
        # Only simple data documents, without object tags or alias expansion.
        if re.search(r"(^|[\s:])[*&!]", body):
            raise ValueError("yaml tags or aliases")
        return yaml.safe_load(body)
    cp = configparser.ConfigParser(interpolation=None)
    cp.read_string(body)
    return {name: dict(cp[name]) for name in cp.sections()}


def cues(paths):
    budget = 65536
    result = []
    for path in sorted(paths):
        if path.suffix.lower() not in {".json", ".toml", ".yaml", ".yml", ".ini", ".cfg"}:
            continue
        if path.is_symlink() or not path.is_file():
            continue
        size = path.stat().st_size
        if size > 16384 or size > budget:
            continue
        budget -= size
        try:
            body = path.read_text(encoding="utf8")
            data = decode(path.suffix.lower(), body)
            found = [Cue(path.name, k, v) for k, v in strings(data)]
        except (ValueError, RecursionError, OSError, configparser.Error, yaml.YAMLError):
            continue
        result.extend(found)
        if len(result) >= 128:
            break
    return tuple(result[:128])


def resolves(cue, name):
    """A literal declaration can name either a callable or its owning class."""
    path = cue.value.replace(":", ".")
    if path == name:
        return True
    short = name.rsplit(".", 1)[-1]
    return path == short and short[:1].isupper()


def repeated(entry, seen):
    return any(entry is prior for prior in seen)
