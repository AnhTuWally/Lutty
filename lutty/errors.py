"""Exceptions raised by the lutty library (the CLI turns them into error messages)."""


class LuttyError(Exception):
    """A user-facing problem: bad settings, missing files, unreadable images ..."""


class Cancelled(LuttyError):
    """The progress callback asked to stop."""


def report(progress, fraction: float, message: str):
    """Call a progress callback; it may return False to cancel."""
    if progress is not None and progress(fraction, message) is False:
        raise Cancelled("cancelled")
