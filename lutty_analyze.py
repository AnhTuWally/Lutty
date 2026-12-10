#!/usr/bin/env python3
"""Compatibility shim: same as `lutty-analyze` / `python -m lutty analyze`."""
import sys

from lutty.cli.analyze import main

if __name__ == "__main__":
    sys.exit(main())
