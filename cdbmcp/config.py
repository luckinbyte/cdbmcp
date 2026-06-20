"""Configuration: JSON file + CLI overrides + cdb discovery."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from dataclasses import dataclass, field
from typing import Optional

# Common install locations for cdb.exe (Windows Debugging Tools / WDK).
_CDB_CANDIDATES = (
    r"C:\Program Files\Windows Kits\10\Debuggers\x64\cdb.exe",
    r"C:\Program Files (x86)\Windows Kits\10\Debuggers\x64\cdb.exe",
    r"C:\Program Files\Debugging Tools for Windows (x64)\cdb.exe",
)


@dataclass
class Timeouts:
    attach: float = 30.0   # wait for cdb to finish attaching
    call: float = 5.0      # watchdog for an inferior-function call
    eval: float = 10.0     # wall-clock cap for a single cdb command


@dataclass
class Output:
    default_format: str = "text"
    max_depth: int = 4
    max_children: int = 100
    string_truncate: int = 200


@dataclass
class Config:
    pid: int = 0
    cdb_path: Optional[str] = None
    symbol_path: str = r"srv*C:\symbols"
    timeouts: Timeouts = field(default_factory=Timeouts)
    output: Output = field(default_factory=Output)
    # "per_query": keep target running, interrupt per evaluate (gdbmcp model).
    # "frozen":     break once at attach, keep target stopped for the session
    #               (debug fallback; freezes the live process).
    pause_mode: str = "per_query"
    # Transport: "stdio" (default, for Claude Code/Cursor) or "http".
    transport: str = "stdio"
    host: str = "127.0.0.1"
    port: int = 8000
    auth_token: Optional[str] = None  # bearer token for the HTTP transport
    # Break a running target via console-ctrl events (needed for per_query on
    # real cdb; disabled in unit tests that drive a fake cdb over pipes).
    console_interrupt: bool = field(default_factory=lambda: sys.platform == "win32")
    # Allow inferior function calls (cdb `.call`) to resolve accessor expressions
    # like `Singleton::Instance()->field`. OFF by default: `.call` RUNS target
    # code (side effects / possible deadlock), which breaks the read-only guard.
    allow_inferior_calls: bool = False


def find_cdb(explicit: Optional[str] = None) -> Optional[str]:
    if explicit and os.path.isfile(explicit):
        return explicit
    env_path = os.environ.get("CDB_PATH")
    if env_path and os.path.isfile(env_path):
        return env_path
    for candidate in _CDB_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    on_path = shutil.which("cdb")
    return on_path


def _apply_json(cfg: Config, data: dict) -> None:
    if "cdb_path" in data and data["cdb_path"]:
        cfg.cdb_path = data["cdb_path"]
    if "symbol_path" in data and data["symbol_path"]:
        cfg.symbol_path = data["symbol_path"]
    if "pause_mode" in data:
        cfg.pause_mode = data["pause_mode"]
    if "transport" in data:
        cfg.transport = data["transport"]
    if "host" in data and data["host"]:
        cfg.host = data["host"]
    if "port" in data and data["port"]:
        cfg.port = int(data["port"])
    if "auth_token" in data and data["auth_token"]:
        cfg.auth_token = data["auth_token"]
    if "allow_inferior_calls" in data:
        cfg.allow_inferior_calls = bool(data["allow_inferior_calls"])

    t = data.get("timeouts", {}) or {}
    for short, long in (("attach", "attach_seconds"), ("call", "call_seconds"),
                        ("eval", "eval_seconds")):
        if long in t:
            setattr(cfg.timeouts, short, float(t[long]))
        elif short in t:
            setattr(cfg.timeouts, short, float(t[short]))

    o = data.get("output", {}) or {}
    for k in ("default_format", "max_depth", "max_children", "string_truncate"):
        if k in o:
            setattr(cfg.output, k, o[k])


def load_config(argv) -> Config:
    ap = argparse.ArgumentParser(
        prog="cdbmcp",
        description="Windows resident-cdb MCP server for read-only C++ memory inspection",
    )
    ap.add_argument("--pid", type=int, required=True, help="target process id to attach to")
    ap.add_argument("--config", help="path to config.json")
    ap.add_argument("--cdb-path", help="path to cdb.exe (else auto-detect)")
    ap.add_argument("--symbol-path", help="symbol path, e.g. srv*C:\\symbols")
    ap.add_argument("--pause-mode", choices=["per_query", "frozen"], default=None)
    ap.add_argument("--transport", choices=["stdio", "http"], default=None)
    ap.add_argument("--host", default=None, help="bind host for HTTP transport")
    ap.add_argument("--port", type=int, default=None, help="bind port for HTTP transport")
    ap.add_argument("--auth-token", default=None,
                    help="bearer token required by the HTTP transport")
    ap.add_argument("--allow-calls", action="store_true",
                    help="enable inferior function calls (cdb .call) for accessor "
                         "expressions like Instance()->field. RUNS target code.")
    args = ap.parse_args(argv)

    cfg = Config(pid=args.pid)

    if args.config:
        with open(args.config, "r", encoding="utf-8") as fh:
            _apply_json(cfg, json.load(fh))

    # CLI / env overrides
    cdb_explicit = args.cdb_path or os.environ.get("CDB_PATH")
    if cdb_explicit:
        cfg.cdb_path = cdb_explicit
    if args.symbol_path:
        cfg.symbol_path = args.symbol_path
    if args.pause_mode:
        cfg.pause_mode = args.pause_mode
    if args.transport:
        cfg.transport = args.transport
    if args.host:
        cfg.host = args.host
    if args.port:
        cfg.port = args.port
    if args.auth_token:
        cfg.auth_token = args.auth_token
    if os.environ.get("CDBMCP_TOKEN") and not cfg.auth_token:
        cfg.auth_token = os.environ["CDBMCP_TOKEN"]
    if args.allow_calls:
        cfg.allow_inferior_calls = True
    if os.environ.get("_NT_SYMBOL_PATH") and args.symbol_path is None:
        cfg.symbol_path = os.environ["_NT_SYMBOL_PATH"]

    if not cfg.cdb_path:
        cfg.cdb_path = find_cdb()

    # Escape hatch / launcher support: a JSON list argv to launch cdb under a
    # wrapper (e.g. ["python","cdb_wrap.py"]). Falls back to a plain string.
    env_cmd = os.environ.get("CDBMCP_CMD")
    if env_cmd:
        try:
            parsed = json.loads(env_cmd)
            cfg.cdb_path = parsed if isinstance(parsed, list) else env_cmd
        except (json.JSONDecodeError, TypeError):
            cfg.cdb_path = env_cmd

    if not cfg.cdb_path:
        raise SystemExit(
            "cdb.exe not found. Install Windows Debugging Tools (Windows Kits), or "
            "pass --cdb-path / set CDB_PATH."
        )
    return cfg
