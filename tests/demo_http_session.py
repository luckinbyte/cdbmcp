"""Demo: cdbmcp as a STANDALONE HTTP process (attaches at startup), queried by a
remote MCP client over streamable-http with bearer auth — the "one long-running
service, many/remote clients" model.

Run:  python tests/demo_http_session.py
"""

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
FX = os.path.join(HERE, "fixtures")
CDB = r"D:\Debuggers\cdb.exe"
TOKEN = "s3cret"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def parse(text):
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    return json.loads(text.strip())


def post(port, headers, body, session=None):
    h = {"Content-Type": "application/json",
         "Accept": "application/json, text/event-stream",
         "Authorization": f"Bearer {TOKEN}"}
    h.update(headers)
    if session:
        h["Mcp-Session-Id"] = session
    req = urllib.request.Request(f"http://127.0.0.1:{port}/mcp",
                                 data=body.encode(), headers=h, method="POST")
    resp = urllib.request.urlopen(req, timeout=30)
    return resp.status, resp.read().decode("utf-8", "replace"), resp.headers


def main():
    target = subprocess.Popen([os.path.join(FX, "target.exe")],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    pid = int(re.search(r"PID=(\d+)", target.stdout.readline()).group(1))
    port = free_port()
    print(f"[demo] standalone HTTP cdbmcp -> fixture pid {pid}, port {port}\n")

    env = os.environ.copy()
    srv = subprocess.Popen(
        [sys.executable, "-m", "cdbmcp", "--transport", "http",
         "--host", "127.0.0.1", "--port", str(port), "--auth-token", TOKEN,
         "--pid", str(pid), "--cdb-path", CDB,
         "--symbol-path", FX + r";srv*C:\symbols", "--pause-mode", "frozen"],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )

    session = {}
    try:
        init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                                      "clientInfo": {"name": "remote-ai", "version": "1"}}})
        # wait for boot
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                st, text, hdrs = post(port, {}, init)
                if st == 200:
                    session["id"] = hdrs.get("Mcp-Session-Id")
                    break
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    print("[demo] server up; got 401 (expected — proving auth gates)")
            except urllib.error.URLError:
                time.sleep(0.4)
        else:
            print("[demo] server did not come up"); return
        print(f"[demo] authenticated initialize OK; session={session['id']}")

        notif = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
        try:
            post(port, {}, notif, session["id"])
        except urllib.error.HTTPError:
            pass

        def ask(tool, args, q):
            body = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                               "params": {"name": tool, "arguments": args}})
            st, text, _ = post(port, {}, body, session["id"])
            msg = parse(text)
            out = msg["result"]["content"][0]["text"]
            shown = out if len(out) <= 500 else out[:500] + " …"
            print("=" * 64)
            print(f"AI (over HTTP): {q}")
            print(f"cdbmcp:\n{shown}\n")

        P = "GameWorld::s_inst->players"
        ask("evaluate", {"expression": f"{P}._Mypair._Myval2._Myval2._Mysize"},
            "How many players are online?")
        ask("map_get", {"map_expr": P, "key_expr": "1003"},
            "Look up player 1003 over the network.")
        ask("enumerate", {"container_expr": "GameWorld::s_inst->items", "limit": 10},
            "Enumerate the item table.")
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
        target.terminate()
        try:
            target.wait(timeout=3)
        except subprocess.TimeoutExpired:
            target.kill()

    print("=" * 64)
    print("[demo] target still alive after HTTP cdbmcp exit:", target.poll() is None)


if __name__ == "__main__":
    main()
