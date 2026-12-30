class UtcClockDriver:
    def now(self):
        return 1700

class TaiDecoyDriver:
    def now(self):
        return -1

def build_alias_map():
    base = {"utc": UtcClockDriver(), "tai": TaiDecoyDriver()}
    raw_aliases = (("zulu", "utc"), ("atomic", "tai"))
    aliases = {}
    for al, canon in raw_aliases:
        aliases[al] = canon
    remap = {}
    for al in ("zulu", "atomic"):
        remap[al] = base[aliases[al]]
    return remap
