#!/usr/bin/env python3
"""Compatibility shim: same as `lutty-simulate` / `python -m lutty simulate`."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lutty.cli.simulate import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
