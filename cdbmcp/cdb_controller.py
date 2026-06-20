"""Resident cdb subprocess controller.

Owns the cdb.exe child process for the whole MCP session (never respawned per
query). Provides the small set of primitives the tools need:

* ``start()``        — launch cdb, attach to the pid, sync on the initial break.
* ``exec_command()`` — run a cdb command while the target is stopped and return
                       its text output (delimited by a sentinel).
* ``interrupt()``    — break a running target (Ctrl-Break + staged sentinel).
* ``go()``           — resume the target.
* ``query()``        — context manager that interrupts before / resumes after a
                       read, serializing one query at a time.
* ``force_break()``  — lock-free break, safe to call from the watchdog thread.
* ``detach()``       — quit-and-detach so the target keeps running.

All engine I/O is funneled through ``_io_lock``; whole queries (the
interrupt/exec/go cycle) are serialized through ``_query_lock``. ``force_break``
takes no lock so it can fire while a query holds them.
"""

from __future__ import annotations

import contextlib
import itertools
import os
import subprocess
import sys
import threading

from .cdb_protocol import CdbStream
from .errors import CdbError

# Set CDBMCP_DEBUG=1 to log every cdb command/response to stderr — the fastest
# way to see what the controller is actually sending/receiving while debugging.
_DEBUG = bool(os.environ.get("CDBMCP_DEBUG"))


def _dbg(msg: str) -> None:
    if _DEBUG:
        sys.stderr.write(msg + "\n")
        sys.stderr.flush()


class CdbController:
    def __init__(self, cfg):
        self.cfg = cfg
        self._tokens = itertools.count()
        self._proc = None
        self._cdb_pid: int | None = None
        self._stream: CdbStream | None = None
        self._io_lock = threading.Lock()    # serialize each send/recv pair
        self._query_lock = threading.Lock()  # serialize whole queries
        self._stopped = True                # is the target currently broken?

    # ---- low-level I/O -------------------------------------------------

    def _next_token(self) -> bytes:
        return f"__MCP{next(self._tokens)}__".encode()

    def _send(self, text: str) -> None:
        self._proc.stdin.write(text.encode("utf-8") + b"\n")
        self._proc.stdin.flush()

    def _sendb(self, data: bytes) -> None:
        self._proc.stdin.write(data)
        self._proc.stdin.flush()

    # ---- lifecycle -----------------------------------------------------

    def start(self) -> None:
        if not self.cfg.cdb_path:
            raise CdbError("cdb path not configured")
        cdb = self.cfg.cdb_path
        argv = list(cdb) if isinstance(cdb, (list, tuple)) else [cdb]
        args = argv + ["-p", str(self.cfg.pid), "-y", self.cfg.symbol_path]

        creationflags = 0
        if self.cfg.console_interrupt and sys.platform == "win32":
            from . import winconsole
            winconsole.ensure_console()  # so we can later signal cdb's group
            creationflags = winconsole.CREATE_NEW_PROCESS_GROUP

        try:
            self._proc = subprocess.Popen(
                args,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
        except OSError as exc:
            raise CdbError(f"failed to launch cdb ({self.cfg.cdb_path}): {exc}")
        self._cdb_pid = self._proc.pid

        self._stream = CdbStream(self._proc.stdout)

        # cdb attaches, hits the initial breakpoint and stops — then it reads
        # stdin. The echo we send now is buffered and processed once stopped,
        # so its arrival marks a successful attach.
        token = self._next_token()
        self._send(f".echo {token.decode()}")
        try:
            self._stream.read_until(token, self.cfg.timeouts.attach)
        except Exception as exc:
            raise CdbError(
                f"cdb did not finish attaching to pid {self.cfg.pid} "
                f"within {self.cfg.timeouts.attach:.0f}s: {exc}"
            )
        self._stopped = True

        # Don't break on first-chance C++ exceptions — a live C++ target raises
        # them constantly, and breaking on each one would freeze it.
        try:
            self.exec_command("sxn eh", self.cfg.timeouts.eval)
        except Exception:
            pass

        # Force-load symbols now. cdb defers symbol loading, and the C++ EE
        # won't resolve unqualified names (GameWorld::Instance, STL fields…)
        # until the module's symbols are actually loaded. One-time cost.
        try:
            self.exec_command(".reload /f", self.cfg.timeouts.attach)
        except Exception:
            pass

        if self.cfg.pause_mode == "per_query":
            self.go()

    def is_alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # ---- core primitives ----------------------------------------------

    def exec_command(self, command: str, timeout: float | None = None) -> str:
        """Run ``command`` while the target is stopped; return its text output."""
        timeout = timeout if timeout is not None else self.cfg.timeouts.eval
        token = self._next_token()
        with self._io_lock:
            self._send(f"{command} ; .echo {token.decode()}")
            raw = self._stream.read_until(token, timeout)
        out = raw.decode("utf-8", "replace")
        _dbg(f"[cdb>>] {command}\n[cdb<<] {out.strip()[:500]}")
        return out

    # ---- typed-evaluation primitives (used by the STL walker) ------------

    def eval_int(self, expr: str, timeout: float | None = None):
        """Evaluate ``expr`` as a small integer via the C++ EE. Returns int or
        None. Wraps in ``(unsigned long)(...)`` so char/bool/pointer-diff
        results land as a clean number rather than a glyph. (``unsigned long``
        is 32-bit on MSVC — fine for _Isnil/equality/count, NOT for pointers.)"""
        from . import formatters
        from .errors import looks_like_error
        raw = self.exec_command(f"?? (unsigned long)({expr})", timeout)
        if looks_like_error(raw):
            return None
        return formatters.parse_int(formatters.clean_cdb_output(raw))

    def eval_ptr(self, expr: str, timeout: float | None = None):
        """Evaluate ``expr`` as a 64-bit address. The C++ EE's
        ``(unsigned __int64)`` cast is unreliable on cdb (often no output), so
        we use the MASM evaluator ``? @@c++(expr)`` which prints a clean
        ``Evaluate expression: <dec> = <hex>`` line; we strip the digit-group
        backtick cdb inserts in 64-bit hex and parse."""
        from . import formatters
        from .errors import looks_like_error
        raw = self.exec_command(f"? @@c++({expr})", timeout)
        if looks_like_error(raw):
            return None
        text = formatters.clean_cdb_output(raw).replace("`", "")
        return formatters.parse_int(text)

    def eval_text(self, expr: str, timeout: float | None = None) -> str:
        """Evaluate ``expr`` via the C++ EE and return its cleaned dump text."""
        from . import formatters
        raw = self.exec_command(f"?? {expr}", timeout)
        return formatters.clean_cdb_output(raw)

    def call_function(self, callee: str, args: str = "", timeout: float | None = None):
        """Call a target function via cdb ``.call`` and return
        ``(ret_type, ret_addr_hex)`` or None.

        WARNING: this RUNS the function inside the debuggee — it has side
        effects and can deadlock. Only call when the caller has opted in
        (cfg.allow_inferior_calls). The reliable return value is parsed from
        cdb's ``.call returns:`` line (rax is NOT reliable after the call)."""
        import re
        timeout = timeout if timeout is not None else self.cfg.timeouts.call
        setup = self.exec_command(f".call {callee}({args})", timeout)
        if "set up for call" not in setup and ".call returns" not in setup:
            return None
        gout = self.exec_command("g", timeout)  # executes; prints ".call returns:"
        m = re.search(r"\.call returns:\s*\n\s*(.+?)\s+(0x[0-9a-fA-F`]+)", gout)
        if not m:
            return None
        rtype = m.group(1).strip()
        for kw in ("class ", "struct ", "union "):
            if rtype.startswith(kw):
                rtype = rtype[len(kw):]
        rtype = rtype.replace(" *", "*").strip()
        return (rtype, m.group(2).replace("`", ""))

    def _break_running(self) -> None:
        """Interrupt a running cdb target. Real cdb over a pipe can't be broken
        by a 0x03 byte, so on Windows we signal its process group via a console
        Ctrl-Break event; otherwise we fall back to the (pipe-ineffective) byte."""
        if self.cfg.console_interrupt and sys.platform == "win32" and self._cdb_pid:
            from . import winconsole
            if winconsole.break_process_group(self._cdb_pid):
                return
        try:
            self._sendb(b"\x03")
        except Exception:
            pass

    def interrupt(self, timeout: float | None = None) -> str:
        """Break a running target. Returns the break-event text."""
        timeout = timeout if timeout is not None else self.cfg.timeouts.eval
        token = self._next_token()
        with self._io_lock:
            self._break_running()                  # break the running target
            self._send(f".echo {token.decode()}")  # staged; runs once stopped
            raw = self._stream.read_until(token, timeout)
        self._stopped = True
        return raw.decode("utf-8", "replace")

    def go(self) -> None:
        with self._io_lock:
            self._send("g")
        self._stopped = False
        _dbg("[cdb>>] g  (resume target)")

    def force_break(self) -> None:
        """Lock-free break — safe from the watchdog thread while a query runs."""
        if self.cfg.console_interrupt and sys.platform == "win32" and self._cdb_pid:
            from . import winconsole
            try:
                winconsole.break_process_group(self._cdb_pid)
                return
            except Exception:
                pass
        try:
            self._sendb(b"\x03")
        except Exception:
            pass

    @contextlib.contextmanager
    def query(self):
        """Interrupt before the read, resume after. Serializes queries."""
        with self._query_lock:
            if self.cfg.pause_mode == "per_query" and not self._stopped:
                self.interrupt()
            yield
            if self.cfg.pause_mode == "per_query":
                try:
                    self.go()
                except Exception:
                    pass

    # ---- shutdown ------------------------------------------------------

    def detach(self) -> None:
        if not self._proc:
            return
        try:
            # If the target is running, break it first so cdb reads the quit
            # (via the console-ctrl break — a raw 0x03 won't work over a pipe).
            # When already stopped, a leading break actually kills the debuggee
            # (observed: rc 0xC0000354), so only break when running.
            if not self._stopped:
                self._break_running()
            self._send("qd")  # quit and detach; the debuggee resumes execution
        except Exception:
            pass
        try:
            self._proc.wait(timeout=3)
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        self._proc = None
