"""Frozen-app entry point for the Lutty desktop app."""
import multiprocessing
import sys

from lutty.gui.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
