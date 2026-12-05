"""One-command entry: invariant tests, then the seeded synthetic desk."""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)


def main() -> int:
    os.chdir(ROOT)
    import pytest

    code = pytest.main(["-q", os.path.join(ROOT, "tests")])
    if code != 0:
        return int(code)
    from mm.cli import main as cli_main

    return int(cli_main())


if __name__ == "__main__":
    raise SystemExit(main())
