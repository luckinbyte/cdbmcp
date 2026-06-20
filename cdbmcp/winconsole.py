"""Windows console-control helpers for interrupting a running cdb target.

A piped stdin cannot deliver a break to cdb while the target is running —
console control events (Ctrl-C / Ctrl-Break) do not flow through pipes, and cdb
only reads stdin commands when stopped. The reliable way to break a running cdb
is ``GenerateConsoleCtrlEvent`` targeting cdb's *process group*, which delivers
a Ctrl-Break that cdb treats as a break even in "go" state.

Requirements for that to work:
* cdb shares a console with us (a child without CREATE_NEW_CONSOLE inherits
  ours; if we have none, we AllocConsole one);
* cdb is launched with CREATE_NEW_PROCESS_GROUP so its group id == its PID and
  we can signal it alone (the signal then does NOT hit cdbmcp itself).

On non-Windows or when unavailable, callers fall back (frozen mode / 0x03).
"""

from __future__ import annotations

import sys

if sys.platform == "win32":
    import ctypes

    _k = ctypes.windll.kernel32
    _u = ctypes.windll.user32
    _CTRL_BREAK_EVENT = 1
    _CREATE_NEW_PROCESS_GROUP = 0x00000200
    _SW_HIDE = 0

    def has_console() -> bool:
        return bool(_k.GetConsoleWindow())

    def ensure_console() -> bool:
        """Make sure we have a console for console-ctrl signalling. Creates (and
        hides) one if we lack it (e.g. launched by an MCP client over pipes)."""
        if has_console():
            return True
        if _k.AllocConsole():
            hwnd = _k.GetConsoleWindow()
            if hwnd:
                _u.ShowWindow(hwnd, _SW_HIDE)
            return True
        return False

    def break_process_group(pid: int) -> bool:
        """Send Ctrl-Break to the given process group (the cdb PID). Returns
        True if the event was signalled."""
        return bool(_k.GenerateConsoleCtrlEvent(_CTRL_BREAK_EVENT, pid))

    CREATE_NEW_PROCESS_GROUP = _CREATE_NEW_PROCESS_GROUP
else:  # pragma: no cover - non-Windows has no cdb anyway
    def has_console() -> bool:
        return False

    def ensure_console() -> bool:
        return False

    def break_process_group(pid: int) -> bool:
        return False

    CREATE_NEW_PROCESS_GROUP = 0
