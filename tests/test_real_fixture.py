"""Real-MSVC-STL walker test (skipped if cdb or the fixture is unavailable).

Builds nothing itself — it assumes `tests/fixtures/target.exe` (+ target.pdb)
exist (build via tests/fixtures/build_with_msvc.bat). Attaches via real cdb and
exercises all three walker families (tree / unordered / vector) and map_get
against live MSVC STL containers.

Run:  python tests/test_real_fixture.py
"""

import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from cdbmcp.config import Config, Timeouts, find_cdb
from cdbmcp.cdb_controller import CdbController
from cdbmcp import container_query

FX = os.path.join(ROOT, "tests", "fixtures")
CDB = r"D:\Debuggers\cdb.exe" if os.path.isfile(r"D:\Debuggers\cdb.exe") else find_cdb()


def _skip():
    if sys.platform != "win32":
        return "Windows only"
    if not CDB:
        return "cdb.exe not found"
    if not os.path.isfile(os.path.join(FX, "target.exe")):
        return "fixture not built (run tests/fixtures/build_with_msvc.bat)"
    return None


def main():
    reason = _skip()
    if reason:
        print(f"SKIPPED: {reason}")
        return

    sleeper = subprocess.Popen([os.path.join(FX, "target.exe")],
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    import re
    pid = int(re.search(r"PID=(\d+)", sleeper.stdout.readline()).group(1))
    try:
        cfg = Config(pid=pid)
        cfg.cdb_path = CDB
        cfg.symbol_path = FX + r";srv*C:\symbols"
        cfg.pause_mode = "frozen"
        cfg.timeouts = Timeouts(attach=60, call=15, eval=25)
        cfg.output.max_depth = 2

        c = CdbController(cfg)
        c.start()

        P = "GameWorld::s_inst->players"
        I = "GameWorld::s_inst->items"

        # map_get on the tree (std::map)
        mg = container_query.map_get(c, cfg, P, "1001", "text")
        assert "0n1001" in mg and "0n101" in mg, f"map_get tree: {mg[:200]}"
        print("  [ok] map_get(std::map, 1001) -> id 1001, hp 101")

        # enumerate the tree
        en = container_query.enumerate_container(c, cfg, P, 10, "text")
        assert "(container, 3 element(s))" in en, f"enumerate tree: {en[:200]}"
        for k in ("0n1001", "0n1002", "0n1003"):
            assert k in en, f"missing key {k} in tree enumerate"
        print("  [ok] enumerate(std::map) -> 3 elements [1001,1002,1003]")

        # unordered_map: map_get + enumerate
        mgu = container_query.map_get(c, cfg, I, "500", "text")
        assert "0n999" in mgu, f"map_get unordered: {mgu[:200]}"
        print("  [ok] map_get(std::unordered_map, 500) -> value 999")
        enu = container_query.enumerate_container(c, cfg, I, 10, "text")
        assert "(container, 2 element(s))" in enu, f"enumerate unordered: {enu[:200]}"
        print("  [ok] enumerate(std::unordered_map) -> 2 elements")

        # vector: items inside player 1001 (tree path to a Player, then .items)
        vec = (f"({P})._Mypair._Myval2._Myval2._Myhead->_Parent->_Left"
               f"->_Myval.second.items")
        env = container_query.enumerate_container(c, cfg, vec, 10, "text")
        assert "(container, 2 element(s))" in env, f"enumerate vector: {env[:200]}"
        print("  [ok] enumerate(std::vector) -> 2 elements")

        # rich json typed tree (dx/NatVis parsed): scalars coerced, string
        # content extracted, nested struct/vector recursed, STL noise pruned.
        from cdbmcp import evaluator
        player = f"({P})._Mypair._Myval2._Myval2._Myhead->_Parent->_Left->_Myval.second"
        js = evaluator.evaluate(c, cfg, player, "json")
        assert '"value": 1001' in js and '"value": "player1001"' in js, \
            f"json tree: {js[:300]}"
        assert '"children"' in js, f"json tree missing children: {js[:200]}"
        print("  [ok] evaluate json -> typed tree (scalars + string + children)")

        c.detach()
        time.sleep(0.6)
        assert sleeper.poll() is None, "fixture died after detach"
        print("  [ok] target survived detach")

        # Opt-in inferior-call accessor resolution (--allow-calls): resolve a
        # leading Singleton::Instance() via cdb .call, then member access.
        cfg.allow_inferior_calls = True
        c2 = CdbController(cfg)
        c2.start()
        try:
            mgc = container_query.map_get(c2, cfg, "GameWorld::Instance()->players",
                                          "1001", "text")
            assert "0n1001" in mgc and "0n101" in mgc, f"allow-calls: {mgc[:200]}"
            print("  [ok] --allow-calls: Instance()->players accessor resolved")
        finally:
            c2.detach()
            time.sleep(0.5)
            if sleeper.poll() is None:
                sleeper.terminate()
    finally:
        if sleeper.poll() is None:
            sleeper.terminate()
        try:
            sleeper.wait(timeout=3)
        except subprocess.TimeoutExpired:
            sleeper.kill()

    print("\nREAL FIXTURE TESTS PASSED")


if __name__ == "__main__":
    main()
