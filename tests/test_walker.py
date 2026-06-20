"""Unit tests for the MSVC STL walker algorithm.

Injects a FakeCtl that interprets the walker's member-access expressions
against small in-memory models of an MSVC _Tree, _Hash chain and vector. This
validates the traversal logic precisely, independent of a real cdb (which isn't
installed in this environment).

Run:  python tests/test_walker.py
"""

import contextlib
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from cdbmcp.stl_walker import StlWalker

_NAV = re.compile(r"->_Parent|->_Left|->_Right")
_NAV_MAP = {"->_Parent": "P", "->_Left": "L", "->_Right": "R"}
_UNORD_HEAD = "_Myval2._Mypair._Myval2._Myhead"


class FakeCtl:
    """Models MSVC _Tree / _Hash / vector by interpreting member-access exprs."""

    def __init__(self, kind="map"):
        # kind: "map"|"set" (tree, pair vs bare value), "unordered",
        #       "unordered_set", "vector"
        self.kind = kind
        # _Tree model: path-from-head -> key (None = sentinel; absent = nil)
        self.tree = {(): None, ("P",): 1002, ("P", "L"): 1001, ("P", "R"): 1003}
        # _Hash model: singly-linked chain. chain[0] is the sentinel head;
        # chain[-1]->_Next loops back to chain[0]. keys[i] is chain[i]'s key.
        self.chain = [0x1000, 0x2000, 0x3000, 0x4000]
        self.keys = [None, 1001, 1002, 1003]

    # ---- the two/three primitives the walker uses ----------------------

    def eval_int(self, expr, timeout=None):
        if "_Mysize" in expr and self.kind in ("unordered", "unordered_set"):
            return len(self.chain) - 1  # unordered element count
        if "_Mylast" in expr and "_Myfirst" in expr and "-" in expr:
            return 3  # vector element count
        if self.kind in ("unordered", "unordered_set"):
            # The _Tree head probe must fail so the walker tries _Hash next.
            if "->_Isnil" in expr and _UNORD_HEAD not in expr:
                return None
            if "==" in expr:  # unordered find: key equality
                key = self._chain_key(expr)
                return 1 if key is not None and key == self._rhs_key(expr) else 0
            return None
        # tree / vector
        if self.kind == "vector" and "_Myhead" in expr and "->_Isnil" in expr:
            return None  # a vector is not a _Tree
        if "==" in expr:
            return 1 if self._tree_key(expr) == self._rhs_key(expr) else 0
        if "->_Isnil" in expr:
            path = self._tree_path(expr)
            if path is None:
                return None
            node = self.tree.get(path, "NIL")
            return 0 if node not in (None, "NIL") else 1
        return None

    def eval_ptr(self, expr, timeout=None):
        # Only an _Hash has the chain path; a real vector/map would fail to
        # resolve it and cdb would return an error (None here).
        if self.kind in ("unordered", "unordered_set") and _UNORD_HEAD in expr:
            depth = expr.count("->_Next")
            return self.chain[depth] if depth < len(self.chain) else self.chain[0]
        # vector base probe (._Myfirst) — any non-None means "path resolves".
        if self.kind == "vector" and "_Myfirst" in expr:
            return 0x5000
        return None

    def eval_text(self, expr, timeout=None):
        if "_Myfirst[" in expr:  # vector element
            idx = int(re.search(r"_Myfirst\[(\d+)\]", expr).group(1))
            return f"item{idx}"
        if _UNORD_HEAD in expr or ("_Myhead" in expr and "->_Next" in expr):
            return self._chain_value(expr)
        # tree / set
        if self.kind == "set" and "_Myval.first" in expr:
            return ""
        path = self._tree_path(expr)
        key = self.tree.get(path) if path else None
        return self._format(key, expr)

    # ---- helpers -------------------------------------------------------

    def _tree_path(self, expr):
        m = re.search(r"_Myhead(.*)", expr)
        if not m:
            return None
        return tuple(_NAV_MAP[t] for t in _NAV.findall(m.group(1)))

    def _tree_key(self, expr):
        path = self._tree_path(expr)
        return self.tree.get(path) if path else None

    def _chain_key(self, expr):
        depth = expr.count("->_Next")
        return self.keys[depth] if depth < len(self.keys) else None

    def _chain_value(self, expr):
        key = self._chain_key(expr)
        if key is None:
            return ""
        if self.kind == "unordered_set" and "_Myval.first" in expr:
            return ""
        return self._format(key, expr)

    def _format(self, key, expr):
        if key is None:
            return ""
        if "_Myval.first" in expr:
            return str(key)
        if "_Myval.second" in expr:
            return f"player{key}"
        if "_Myval" in expr:
            return f"setval{key}"
        return str(key)

    def _rhs_key(self, expr):
        m = re.search(r"==\s*\(?([^()]+?)\)?$", expr.strip())
        try:
            return int(m.group(1).strip()) if m else None
        except ValueError:
            return None

    @contextlib.contextmanager
    def query(self):
        yield

    def force_break(self):
        pass

    def is_alive(self):
        return True


def _walker(kind="map"):
    return StlWalker(FakeCtl(kind), cfg=object())


# ---- tree ---------------------------------------------------------------

def test_map_enumerate_inorder():
    keys = [int(i["key"]) for i in _walker("map").enumerate("w->players", 100)]
    assert keys == [1001, 1002, 1003], keys
    assert _walker("map").enumerate("w->players", 100)[1] == \
        {"key": "1002", "value": "player1002"}
    print("  [ok] map enumerate inorder ->", keys)


def test_map_enumerate_limit():
    assert len(_walker("map").enumerate("w->players", 2)) == 2
    print("  [ok] map enumerate respects limit")


def test_map_find_hit_and_miss():
    w = _walker("map")
    assert w.find("w->players", "1002")["value"] == "player1002"
    assert w.find("w->players", "9999") is None
    print("  [ok] map find hit/miss")


def test_set_enumerate():
    vals = [i["value"] for i in _walker("set").enumerate("w->tags", 100)]
    assert vals == ["setval1001", "setval1002", "setval1003"], vals
    assert "key" not in _walker("set").enumerate("w->tags", 100)[0]
    print("  [ok] set enumerate (value-only)")


# ---- unordered ----------------------------------------------------------

def test_unordered_enumerate():
    keys = [int(i["key"]) for i in _walker("unordered").enumerate("w->umap", 100)]
    assert keys == [1001, 1002, 1003], keys
    assert _walker("unordered").enumerate("w->umap", 100)[0] == \
        {"key": "1001", "value": "player1001"}
    print("  [ok] unordered_map enumerate ->", keys)


def test_unordered_find_hit_and_miss():
    w = _walker("unordered")
    assert w.find("w->umap", "1003")["value"] == "player1003"
    assert w.find("w->umap", "9999") is None
    print("  [ok] unordered_map find hit/miss")


def test_unordered_set_enumerate():
    vals = [i["value"] for i in _walker("unordered_set").enumerate("w->uset", 100)]
    assert vals == ["setval1001", "setval1002", "setval1003"], vals
    print("  [ok] unordered_set enumerate (value-only)")


def test_unordered_loop_terminates():
    # A 1000-element limit must NOT cause the chain walk to spin: it stops at
    # the sentinel (address match). Confirms loop-back termination.
    items = _walker("unordered").enumerate("w->umap", 1000)
    assert len(items) == 3, len(items)
    print("  [ok] unordered walk terminates at sentinel")


# ---- vector + fallback --------------------------------------------------

def test_vector_enumerate():
    assert [i["value"] for i in _walker("vector").enumerate("w->items", 100)] == \
        ["item0", "item1", "item2"]
    print("  [ok] vector enumerate")


def test_non_walkable_returns_none():
    class Blank:
        def eval_int(self, e, timeout=None): return None
        def eval_ptr(self, e, timeout=None): return None
        def eval_text(self, e, timeout=None): return ""
    assert StlWalker(Blank(), cfg=object()).enumerate("x", 10) is None
    print("  [ok] non-walkable -> None (dx fallback path)")


def main():
    for t in (test_map_enumerate_inorder, test_map_enumerate_limit,
              test_map_find_hit_and_miss, test_set_enumerate,
              test_unordered_enumerate, test_unordered_find_hit_and_miss,
              test_unordered_set_enumerate, test_unordered_loop_terminates,
              test_vector_enumerate, test_non_walkable_returns_none):
        print(f"== {t.__name__} ==")
        t()
    print("\nWALKER TESTS PASSED")


if __name__ == "__main__":
    main()
