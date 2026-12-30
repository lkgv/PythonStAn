__all__ = ["entry"]
import parsers

from operator import methodcaller

def parse_entry(box, raw):
    p = object.__getattribute__(box, "_p")
    if not isinstance(p, parsers.IsoParser):
        return -1
    return methodcaller("decode", raw)(p)

def entry():
    box = parsers.ParserBox("iso")
    return parse_entry(box, "2026-12-16")
