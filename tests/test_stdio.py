"""Full stdio MCP handshake test against a fake cdb.

Launches `python -m cdbmcp` with CDBMCP_CMD pointing at fake_cdb.py, then
talks real MCP JSON-RPC (newline-delimited) over its stdin/stdout: initialize,
tools/list, tools/call. Run:

    python tests/test_stdio.py
"""

import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(HERE, "fake_cdb.py")

env = os.environ.copy()
env["CDBMCP_CMD"] = json.dumps([sys.executable, FAKE])

proc = subprocess.Popen(
    [sys.executable, "-m", "cdbmcp", "--pid", "0", "--pause-mode", "frozen"],
    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    env=env,
)

responses = {}


def send(obj):
    proc.stdin.write(json.dumps(obj).encode("utf-8") + b"\n")
    proc.stdin.flush()


def read_until(wanted, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        raw = proc.stdout.readline()
        if not raw:
            break
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("id") in wanted:
            responses[msg["id"]] = msg
            if all(i in responses for i in wanted):
                return
    raise AssertionError(
        f"timed out waiting for {wanted}; got {list(responses)}; "
        f"stderr=\n{proc.stderr.read().decode('utf-8','replace')}"
    )


try:
    send({"jsonrpc": "2.0", "id": 1, "method": "initialize",
          "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                     "clientInfo": {"name": "test", "version": "1"}}})
    read_until({1})
    assert "result" in responses[1], responses[1]
    print("  [ok] initialize ->", responses[1]["result"].get("serverInfo"))

    send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    read_until({2})
    names = {t["name"] for t in responses[2]["result"]["tools"]}
    assert names == {"evaluate", "map_get", "enumerate"}, names
    print("  [ok] tools/list ->", sorted(names))

    send({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
          "params": {"name": "evaluate",
                     "arguments": {"expression":
                                   "GameWorld::Instance()->FindPlayer(1001)->hp"}}})
    read_until({3})
    text = responses[3]["result"]["content"][0]["text"]
    assert "102" in text, text
    print("  [ok] tools/call evaluate ->", text.strip())

    print("\nSTDIO HANDSHAKE OK")
finally:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
