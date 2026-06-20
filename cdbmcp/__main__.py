"""CLI entry point: parse args -> attach -> serve MCP over stdio.

Usage:
    python -m cdbmcp --pid <PID> [--config config.json] [--cdb-path C:\\...] [--pause-mode per_query]

The MCP client (Claude Code / Cursor / claude.ai) launches this as a subprocess
and talks JSON-RPC over its stdin/stdout.
"""

from __future__ import annotations

import sys

from . import lifecycle, mcp_server
from .cdb_controller import CdbController
from .config import load_config
from .errors import CdbError


def main() -> None:
    cfg = load_config(sys.argv[1:])
    ctl = CdbController(cfg)

    try:
        ctl.start()
    except CdbError as exc:
        print(f"[cdbmcp] attach failed: {exc}", file=sys.stderr)
        sys.exit(1)

    lifecycle.install(ctl)

    if cfg.allow_inferior_calls:
        print(
            "[cdbmcp] WARNING: inferior function calls (.call) are ENABLED. "
            "Accessor expressions like Instance()->field will RUN target code, "
            "which can have side effects or deadlock. This breaks the read-only "
            "guarantee.",
            file=sys.stderr, flush=True,
        )

    server = mcp_server.build_server(ctl, cfg)

    if cfg.transport == "http":
        from .http_transport import serve
        print(
            f"[cdbmcp] attached to pid {cfg.pid} via {cfg.cdb_path} "
            f"(pause_mode={cfg.pause_mode})",
            file=sys.stderr, flush=True,
        )
        serve(server, cfg)
    else:
        print(
            f"[cdbmcp] attached to pid {cfg.pid} via {cfg.cdb_path} "
            f"(pause_mode={cfg.pause_mode}); serving MCP over stdio",
            file=sys.stderr, flush=True,
        )
        server.run()  # blocks; stdio transport


if __name__ == "__main__":
    main()
