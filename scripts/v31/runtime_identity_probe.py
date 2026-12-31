"""Observe object identity and module paths in addition to the original evidence."""
from __future__ import annotations

import sys
from unittest.mock import patch

if __name__ == "__main__":
    sys.path.insert(0, "/support")
    import runtime_types as engine
    from runtime_identity import observe
else:
    from scripts.v31 import runtime_types as engine
    from pythonstan.clients_and_eval.runtime_identity import observe


class IdentityCapture(engine.Capture):
    _frame = None

    def record(self, frame, action, arg):
        prior, self._frame = self._frame, frame
        try:
            return super().record(frame, action, arg)
        finally:
            self._frame = prior

    def typename(self, obj):
        label = super().typename(obj)
        record = observe(obj, self.names, frame=self._frame)
        return label, record.is_class, record.class_name, record.resolution, record.file_label


if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 12) or len(sys.argv) != 3:
        raise SystemExit("Use the isolated CPython 3.12 runner")
    with patch.object(engine, "Capture", IdentityCapture):
        raise SystemExit(engine.run(int(sys.argv[1]), sys.argv[2]))
