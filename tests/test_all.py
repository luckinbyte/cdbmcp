"""End-to-end-ish tests against a fake cdb (no real cdb / compiler needed).

Drives the real CdbController + protocol + evaluator + container tools against
tests/fake_cdb.py, and checks the FastMCP tool registrations. Run:

    python tests/test_all.py
"""

import asyncio
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from cdbmcp import container_query, evaluator, mcp_server
from cdbmcp.cdb_controller import CdbController
from cdbmcp.config import Config, Timeouts


def make_cfg(pause_mode: str) -> Config:
    cfg = Config(pid=0)
    cfg.cdb_path = [sys.executable, os.path.join(HERE, "fake_cdb.py")]
    cfg.symbol_path = "srv*."
    cfg.pause_mode = pause_mode
    cfg.timeouts = Timeouts(attach=5, call=3, eval=5)
    return cfg


def test_controller_exec_frozen():
    cfg = make_cfg("frozen")
    ctl = CdbController(cfg)
    ctl.start()
    try:
        out = ctl.exec_command("?? GameWorld::Instance()->FindPlayer(1001)->hp")
        assert "102" in out, f"expected 102 in: {out!r}"
        print("  [ok] controller exec (frozen) ->", out.strip())
    finally:
        ctl.detach()
    assert not ctl.is_alive(), "cdb subprocess should be gone after detach"


def test_controller_query_per_query():
    cfg = make_cfg("per_query")
    ctl = CdbController(cfg)
    ctl.start()  # leaves target "running"
    try:
        with ctl.query():  # interrupt -> exec -> resume
            out = ctl.exec_command("?? GameWorld::Instance()->FindPlayer(1001)->hp")
        assert "102" in out, f"expected 102 in: {out!r}"
        print("  [ok] controller query+interrupt (per_query) ->", out.strip())
    finally:
        ctl.detach()


def test_evaluator_text_and_json():
    cfg = make_cfg("frozen")
    ctl = CdbController(cfg)
    ctl.start()
    try:
        text = evaluator.evaluate(ctl, cfg,
                                  "GameWorld::Instance()->FindPlayer(1001)->hp", "text")
        assert "102" in text, text
        js = evaluator.evaluate(ctl, cfg,
                                "GameWorld::Instance()->FindPlayer(1001)->hp", "json")
        assert '"value"' in js and "102" in js, js
        print("  [ok] evaluator text+json")

        bad = evaluator.evaluate(ctl, cfg, "x = 5", "text")
        assert "read-only" in bad, bad
        print("  [ok] evaluator read-only guard ->", bad)
    finally:
        ctl.detach()


def test_container_tools():
    cfg = make_cfg("frozen")
    ctl = CdbController(cfg)
    ctl.start()
    try:
        enum_out = container_query.enumerate_container(
            ctl, cfg, "GameWorld::Instance()->players", limit=10, fmt="text")
        assert "1001" in enum_out, enum_out
        mg = container_query.map_get(
            ctl, cfg, "GameWorld::Instance()->players", "(int)1001", fmt="text")
        assert "1001" in mg, mg
        print("  [ok] enumerate + map_get")
    finally:
        ctl.detach()


def test_mcp_tools_registered():
    cfg = make_cfg("frozen")

    async def check():
        srv = mcp_server.build_server(object(), cfg)
        tools = await srv.list_tools()
        return {t.name for t in tools}

    names = asyncio.run(check())
    assert names == {"evaluate", "map_get", "enumerate"}, names
    print("  [ok] MCP tools registered ->", sorted(names))


def main():
    tests = [
        test_controller_exec_frozen,
        test_controller_query_per_query,
        test_evaluator_text_and_json,
        test_container_tools,
        test_mcp_tools_registered,
    ]
    for t in tests:
        print(f"== {t.__name__} ==")
        t()
    print("\nALL TESTS PASSED")


if __name__ == "__main__":
    main()
