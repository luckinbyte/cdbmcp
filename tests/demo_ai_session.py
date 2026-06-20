"""End-to-end demo: drive cdbmcp (real cdb + real fixture) as an MCP client
and run a realistic AI inspection session — the same exchanges an AI in Claude
Code / Cursor would make once cdbmcp is wired into mcpServers.

Run:  python tests/demo_ai_session.py
"""

import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FX = os.path.join(HERE, "fixtures")
CDB = r"D:\Debuggers\cdb.exe"


def main():
    target = subprocess.Popen([os.path.join(FX, "target.exe")],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    pid = int(re.search(r"PID=(\d+)", target.stdout.readline()).group(1))
    print(f"[demo] fixture pid = {pid}\n")

    env = os.environ.copy()
    proc = subprocess.Popen(
        [sys.executable, "-m", "cdbmcp", "--pid", str(pid),
         "--cdb-path", CDB, "--symbol-path", FX + r";srv*C:\symbols",
         "--pause-mode", "frozen"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=env,
    )
    responses = {}

    def send(obj):
        proc.stdin.write(json.dumps(obj).encode() + b"\n")
        proc.stdin.flush()

    def call_until(wanted, timeout=60.0):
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
        return

    def ask(tool, args, q):
        qid = len(responses) + 1
        print("=" * 72)
        print(f"AI: {q}")
        send({"jsonrpc": "2.0", "id": qid, "method": "tools/call",
              "params": {"name": tool, "arguments": args}})
        call_until({qid})
        text = responses[qid]["result"]["content"][0]["text"]
        shown = text if len(text) <= 700 else text[:700] + " …(truncated)"
        print(f"cdbmcp:\n{shown}\n")

    try:
        send({"jsonrpc": "2.0", "id": 0, "method": "initialize",
              "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                         "clientInfo": {"name": "demo", "version": "1"}}})
        call_until({0})
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        P = "GameWorld::s_inst->players"
        # 1) how many players?
        ask("evaluate",
            {"expression": f"{P}._Mypair._Myval2._Myval2._Mysize"},
            "How many players are in the world?")
        # 2) look one up by key
        ask("map_get", {"map_expr": P, "key_expr": "1002"},
            "Show me player 1002 (name, hp).")
        # 3) enumerate the unordered item table
        ask("enumerate", {"container_expr": "GameWorld::s_inst->items", "limit": 10},
            "List every Item in the global item table.")
        # 4) rich typed JSON tree of the whole players map
        ask("evaluate", {"expression": P, "format": "json"},
            "Give me the whole players map as structured JSON.")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        target.terminate()
        try:
            target.wait(timeout=3)
        except subprocess.TimeoutExpired:
            target.kill()

    print("=" * 72)
    print("[demo] done — target survived:", target.poll() is None)


if __name__ == "__main__":
    main()
