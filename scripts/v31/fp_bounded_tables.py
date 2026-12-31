"""Compare both directions against identical source-level controls."""
from __future__ import annotations

import sys

from scripts.v31.fp_lowering_tables import compare


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    if len(sys.argv) == 3 and sys.argv[1] == "--build":
        assert sys.argv[2] in ("bounded", "scan")
        compare("unified", sys.argv[2], True)
    elif len(sys.argv) == 1:
        for name in ("bounded", "scan"):
            compare("unified", name, False)
    else:
        raise SystemExit("Use --build bounded|scan or no arguments")
