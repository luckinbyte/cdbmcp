"""Cancellable wall-clock watchdog.

Fires ``callback`` once after ``timeout`` seconds unless cancelled first. Used
to abort a runaway inferior-function call inside cdb: on fire it forces a break
into the engine (Ctrl-Break byte) so a stuck evaluate can return.
"""

from __future__ import annotations

import threading
from typing import Callable, Optional


class Watchdog:
    def __init__(self, timeout: float, callback: Callable[[], None]):
        # A non-positive timeout means "disabled".
        self.timeout = timeout if timeout > 0 else float("inf")
        self._callback = callback
        self._timer: Optional[threading.Timer] = None
        self._cancelled = False

    def start(self) -> "Watchdog":
        if self.timeout == float("inf"):
            return self
        self._timer = threading.Timer(self.timeout, self._fire)
        self._timer.daemon = True
        self._timer.start()
        return self

    def cancel(self) -> None:
        self._cancelled = True
        if self._timer is not None:
            self._timer.cancel()

    def _fire(self) -> None:
        if self._cancelled:
            return
        try:
            self._callback()
        except Exception:
            # The watchdog must never raise into the timer thread.
            pass
