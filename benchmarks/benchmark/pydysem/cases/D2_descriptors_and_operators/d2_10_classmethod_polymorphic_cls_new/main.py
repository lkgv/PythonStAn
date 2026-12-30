__all__ = ["entry"]
import records

def entry():
    return records.MetricRec.from_wire("ok_frame")
