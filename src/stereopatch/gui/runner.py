"""Run blocking work off the UI thread and marshal results back.

Tk is not thread safe, so worker threads never touch widgets. They put
messages on a queue; the UI thread drains it with :meth:`TaskRunner.pump`
(scheduled via ``after()`` by the window, or called directly in tests).
"""
from __future__ import annotations

import queue
import threading
import traceback
from typing import Any, Callable, Optional


class TaskRunner:
    def __init__(self) -> None:
        self._q: "queue.Queue[Callable[[], None]]" = queue.Queue()
        self._busy = 0
        self._lock = threading.Lock()

    @property
    def busy(self) -> bool:
        with self._lock:
            return self._busy > 0

    def post(self, fn: Callable[[], None]) -> None:
        """Thread-safe: schedule *fn* to run on the UI thread at next pump."""
        self._q.put(fn)

    def submit(
        self,
        work: Callable[[], Any],
        on_done: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[BaseException], None]] = None,
        *,
        threaded: bool = True,
    ) -> Optional[threading.Thread]:
        """Run *work* in a thread; deliver the result/exception via the queue."""
        with self._lock:
            self._busy += 1

        def body() -> None:
            try:
                result = work()
            except BaseException as exc:  # noqa: BLE001 - delivered to UI
                exc.__traceback_text__ = traceback.format_exc()  # type: ignore[attr-defined]
                self.post(lambda e=exc: self._finish(on_error, e))
            else:
                self.post(lambda r=result: self._finish(on_done, r))

        if not threaded:
            body()
            return None
        t = threading.Thread(target=body, name="stereopatch-gui-worker", daemon=True)
        t.start()
        return t

    def _finish(self, cb: Optional[Callable[[Any], None]], value: Any) -> None:
        with self._lock:
            self._busy = max(0, self._busy - 1)
        if cb is not None:
            cb(value)

    def pump(self, limit: int = 200) -> int:
        """Run queued UI callbacks. Returns how many ran."""
        n = 0
        while n < limit:
            try:
                fn = self._q.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception:  # pragma: no cover - never kill the pump
                traceback.print_exc()
            n += 1
        return n
