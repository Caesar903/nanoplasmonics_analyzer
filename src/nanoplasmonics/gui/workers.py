"""Background execution with progress and cancellation."""
from __future__ import annotations

import traceback
from typing import Any, Callable, Optional

from .qt import QtCore, QtWidgets, Qt, Signal

TaskFunction = Callable[[Callable[[int, int, str], None], Callable[[], bool]], Any]


class WorkerSignals(QtCore.QObject):
    progress = Signal(int, int, str)
    finished = Signal(object)
    failed = Signal(str, str)


class Worker(QtCore.QRunnable):
    """Runs ``fn(progress, cancelled)`` in the global thread pool."""

    def __init__(self, fn: TaskFunction) -> None:
        super().__init__()
        self.fn = fn
        self.signals = WorkerSignals()
        self._cancelled = False
        self.setAutoDelete(False)

    def cancel(self) -> None:
        self._cancelled = True

    def is_cancelled(self) -> bool:
        return self._cancelled

    def run(self) -> None:
        try:
            result = self.fn(self.signals.progress.emit, self.is_cancelled)
        except Exception as exc:  # reported to the user, never swallowed
            self.signals.failed.emit(str(exc), traceback.format_exc())
        else:
            self.signals.finished.emit(result)


def run_task(parent: QtWidgets.QWidget, title: str, fn: TaskFunction,
             on_done: Callable[[Any], None],
             on_error: Optional[Callable[[str], None]] = None) -> Worker:
    """Run ``fn`` in the background behind a modal progress dialog."""
    dialog = QtWidgets.QProgressDialog(title, "Abbrechen", 0, 0, parent)
    dialog.setWindowTitle("Bitte warten")
    dialog.setWindowModality(Qt.WindowModality.WindowModal)
    dialog.setMinimumDuration(250)
    dialog.setAutoClose(False)
    dialog.setAutoReset(False)
    worker = Worker(fn)
    active = getattr(parent, "_active_workers", None)
    if active is None:
        active = []
        setattr(parent, "_active_workers", active)
    active.append(worker)

    def progress(done: int, total: int, text: str) -> None:
        dialog.setMaximum(max(total, 0))
        dialog.setValue(min(done, total))
        if text:
            dialog.setLabelText(f"{title}\n{text}")

    def cleanup() -> None:
        dialog.close()
        if worker in active:
            active.remove(worker)

    def finished(result: Any) -> None:
        cleanup()
        on_done(result)

    def failed(message: str, details: str) -> None:
        cleanup()
        if on_error is not None:
            on_error(message)
        else:
            box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Icon.Critical, "Fehler",
                                        f"{title} ist fehlgeschlagen:\n{message}",
                                        QtWidgets.QMessageBox.StandardButton.Ok, parent)
            box.setDetailedText(details)
            box.exec()

    worker.signals.progress.connect(progress)
    worker.signals.finished.connect(finished)
    worker.signals.failed.connect(failed)
    dialog.canceled.connect(worker.cancel)
    QtCore.QThreadPool.globalInstance().start(worker)
    return worker
