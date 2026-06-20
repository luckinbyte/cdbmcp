"""Byte-oriented reader for a resident cdb subprocess.

cdb has no machine-readable protocol like GDB/MI — its output is plain text and
its prompt (``0:000>``) carries no trailing newline. So we delimit command
output with an explicit sentinel: every command is issued as
``<cmd> ; .echo <token>`` and we read raw bytes until the token appears.

This module owns one background thread that pumps cdb's merged stdout/stderr
into a rolling byte buffer; ``read_until(token, timeout)`` blocks (on a
condition variable) until the token is seen, then returns everything received
before it and keeps the remainder for the next read.
"""

from __future__ import annotations

import threading
import time


class CdbClosedError(Exception):
    """Raised when cdb's stdout reaches EOF before the awaited token."""

    def __init__(self, message: str, remaining: bytes = b""):
        super().__init__(message)
        self.remaining = remaining


class CdbStream:
    def __init__(self, stdout):
        self._stdout = stdout
        self._buf = bytearray()
        self._cv = threading.Condition(threading.Lock())
        self._eof = False
        self._reader = threading.Thread(target=self._read_loop, name="cdb-reader", daemon=True)
        self._reader.start()

    def _read_loop(self) -> None:
        # read1() returns whatever is available without waiting for a newline,
        # which is essential because cdb's prompt is not newline-terminated.
        try:
            while True:
                chunk = self._stdout.read1(4096)
                if not chunk:
                    break
                with self._cv:
                    self._buf.extend(chunk)
                    self._cv.notify_all()
        except (OSError, ValueError):
            pass
        finally:
            with self._cv:
                self._eof = True
                self._cv.notify_all()

    def read_until(self, token: bytes, timeout: float) -> bytes:
        """Block until ``token`` appears in the stream, returning all bytes
        received before it. Raises ``TimeoutError`` if ``token`` does not arrive
        within ``timeout`` seconds, or ``CdbClosedError`` if the stream ends."""
        deadline = time.monotonic() + timeout
        with self._cv:
            while True:
                idx = self._buf.find(token)
                if idx >= 0:
                    out = bytes(self._buf[:idx])
                    del self._buf[:idx + len(token)]
                    return out
                if self._eof:
                    remaining = bytes(self._buf)
                    self._buf.clear()
                    raise CdbClosedError("cdb stream closed", remaining)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        f"cdb did not produce sentinel within {timeout:.1f}s"
                    )
                self._cv.wait(timeout=remaining)

    @property
    def is_eof(self) -> bool:
        with self._cv:
            return self._eof
