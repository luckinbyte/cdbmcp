"""Real-cdb end-to-end test (skipped if no cdb is available).

Spawns a sleeper process, attaches cdbmcp's real CdbController to it via cdb,
runs a command in both pause modes, and asserts the target SURVIVES detach.
This validates the parts that fake_cdb can't: real cdb text output, the
console-ctrl interrupt of a running target, and clean quit-and-detach.

Run:  python tests/test_real_cdb.py
"""

import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from cdbmcp.config import Config, Timeouts, find_cdb
from cdbmcp.cdb_controller import CdbController

# Prefer the D-drive copy we installed, then any auto-detected cdb.
_CDB = r"D:\Debuggers\cdb.exe" if os.path.isfile(r"D:\Debuggers\cdb.exe") else find_cdb()


def _skip():
    if sys.platform != "win32":
        return "Windows only"
    if not _CDB:
        return "cdb.exe not found (install Debugging Tools, or copy to D:\\Debuggers)"
    return None


def _trial(mode):
    sleeper = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(600)"])
    try:
        pid = sleeper.pid
        cfg = Config(pid=pid)
        cfg.cdb_path = _CDB
        cfg.symbol_path = r"srv*C:\symbols"
        cfg.pause_mode = mode
        cfg.timeouts = Timeouts(attach=40, call=8, eval=15)

        ctl = CdbController(cfg)
        ctl.start()
        with ctl.query():
            out = ctl.exec_command("? 6+6")
        ctl.detach()

        assert "00000000`0000000c" in out.replace(" ", "").lower() or "12" in out, out
        time.sleep(0.8)
        assert sleeper.poll() is None, f"target died after detach (mode={mode})"
        print(f"  [ok] {mode}: exec worked, target survived detach")
    finally:
        if sleeper.poll() is None:
            sleeper.terminate()
        try:
            sleeper.wait(timeout=3)
        except subprocess.TimeoutExpired:
            sleeper.kill()


def main():
    reason = _skip()
    if reason:
        print(f"SKIPPED: {reason}")
        return
    print(f"using cdb: {_CDB}")
    _trial("frozen")
    _trial("per_query")
    print("\nREAL CDB TESTS PASSED")


if __name__ == "__main__":
    main()
