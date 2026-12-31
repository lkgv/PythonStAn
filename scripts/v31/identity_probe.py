"""Reobserve the suite with a per-event class identity predicate."""

from __future__ import annotations

import sys
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, "/support")
    import runtime_types as engine
    from class_evidence import inspect_class
else:
    from scripts.v31 import runtime_types as engine
    from scripts.v31.class_evidence import inspect_class


class IdentityCapture(engine.Capture):
    def typename(self, obj):
        return super().typename(obj), *inspect_class(obj)


def run(kind):
    with patch.object(engine, "Capture", IdentityCapture):
        return engine.run(46, kind)


if __name__ == "__main__":
    if (
        not __debug__
        or sys.version_info[:2] != (3, 12)
        or len(sys.argv) != 3
        or sys.argv[1] != "46"
    ):
        raise SystemExit("Use the isolated Mezzanine runner")
    raise SystemExit(run(sys.argv[2]))
