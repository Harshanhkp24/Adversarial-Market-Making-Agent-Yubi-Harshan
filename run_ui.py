"""Launch the local web dashboard from a source checkout."""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from mm.cli import main


if __name__ == "__main__":
    raise SystemExit(main(["--ui", *sys.argv[1:]]))
