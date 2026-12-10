#!/usr/bin/env python3
"""Compatibility shim: same as `lutty-diag` / `python -m lutty diag`."""
import sys

from lutty.cli.diag import main

if __name__ == "__main__":
    sys.exit(main())
