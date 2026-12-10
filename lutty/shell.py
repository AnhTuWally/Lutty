"""Command lines users can paste into their own terminal (POSIX shells or Windows cmd)."""

from __future__ import annotations

import shlex
import subprocess
import sys
from typing import Optional


def join(args: list[str], windows: Optional[bool] = None) -> str:
    """Quote ``args`` for the user's shell: cmd.exe/PowerShell-friendly double quotes on
    Windows, POSIX quoting elsewhere."""
    if windows if windows is not None else sys.platform == "win32":
        return subprocess.list2cmdline([str(a) for a in args])
    return shlex.join(str(a) for a in args)


def split(cmd: str, windows: Optional[bool] = None) -> list[str]:
    """Inverse of :func:`join` (for tests and tooling)."""
    if windows if windows is not None else sys.platform == "win32":
        return _split_windows(cmd)
    return shlex.split(cmd)


def _split_windows(cmd: str) -> list[str]:
    """Parse a command line the way the MS C runtime does (inverse of list2cmdline)."""
    out, cur, i, quoted, have = [], [], 0, False, False
    while i < len(cmd):
        c = cmd[i]
        if c == "\\":
            j = i
            while j < len(cmd) and cmd[j] == "\\":
                j += 1
            n = j - i
            if j < len(cmd) and cmd[j] == '"':
                cur.append("\\" * (n // 2))
                if n % 2:
                    cur.append('"')
                    j += 1
                i = j
            else:
                cur.append("\\" * n)
                i = j
            have = True
            continue
        if c == '"':
            quoted = not quoted
            have = True
        elif c in " \t" and not quoted:
            if have:
                out.append("".join(cur))
                cur, have = [], False
        else:
            cur.append(c)
            have = True
        i += 1
    if have:
        out.append("".join(cur))
    return out
