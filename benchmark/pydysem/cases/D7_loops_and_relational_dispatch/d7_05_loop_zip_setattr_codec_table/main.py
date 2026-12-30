__all__ = ["entry"]
import pkt_codecs

def run_frame(tbl, fmt, payload):
    loader = getattr(tbl, "load_" + fmt)
    return loader(payload)

def entry():
    t = pkt_codecs.build_table()
    return run_frame(t, "json", "{}")
