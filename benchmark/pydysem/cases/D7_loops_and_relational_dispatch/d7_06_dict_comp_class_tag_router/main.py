__all__ = ["entry"]
import specs_mod

def parse_wire(routes, key, raw):
    fn = routes[key]
    return fn(raw)

def entry():
    r = specs_mod.build_router()
    return parse_wire(r, "fmt_iso", "2026")
