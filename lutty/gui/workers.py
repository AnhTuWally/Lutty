"""Run library calls in a background thread with progress, cancel and error signals."""

from __future__ import annotations

import logging
import traceback

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..errors import Cancelled, LuttyError

log = logging.getLogger(__name__)


class WorkerSignals(QObject):
    progress = Signal(float, str)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()
    done = Signal()            # always emitted last, whatever the outcome


class Worker(QRunnable):
    """Calls ``fn(*args, progress=callback, **kwargs)`` off the UI thread.

    Keep a reference to the Worker while it runs (its signals live on it).
    """

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.setAutoDelete(False)
        self.fn, self.args, self.kwargs = fn, args, kwargs
        self.signals = WorkerSignals()
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def _progress(self, fraction: float, message: str):
        self.signals.progress.emit(float(fraction), message)
        return not self._cancel

    def run(self):
        try:
            result = self.fn(*self.args, progress=self._progress, **self.kwargs)
        except Cancelled:
            self.signals.cancelled.emit()
        except LuttyError as e:
            self.signals.failed.emit(str(e))
        except Exception as e:                       # a bug - show it, keep the app alive
            log.error("worker crashed:\n%s", traceback.format_exc())
            self.signals.failed.emit(f"Unexpected error: {e!r}\n\n{traceback.format_exc()}")
        else:
            self.signals.finished.emit(result)
        self.signals.done.emit()

    def start(self):
        QThreadPool.globalInstance().start(self)
        return self


def guarded(owner: QObject, fn):
    """Wrap a worker callback so it does nothing once ``owner`` (a widget) is gone.

    Workers outlive the widgets that started them (closing a project or the window while a
    check or analysis runs); their queued signals must not touch deleted widgets.
    """
    import shiboken6

    def call(*args):
        if shiboken6.isValid(owner):
            return fn(*args)
    return call
