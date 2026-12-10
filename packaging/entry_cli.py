"""Frozen-app entry point for the command-line tools: lutty diag | analyze | simulate | gui."""
import multiprocessing
import sys

from lutty.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
