"""MSVC STL container walker — read elements by walking the internal layout,
with no inlined STL method calls (no find()/operator[]/at()).

It drives cdb's C++ expression evaluator (``??``) along the stable MSVC member
paths, so the engine resolves every offset / inheritance / compressed-pair hop
at runtime — nothing is hardcoded. Three container families are supported:

* std::map / set / multimap / multiset (red-black tree, ``_Tree``):
    node ``->_Left`` / ``->_Right`` / ``->_Isnil``  (``_Isnil`` terminates leaves)
    node ``->_Myval``                          value (pair: ``.first`` / ``.second``)
  Root is ``_Myhead->_Parent``; the sentinel and leaves' children carry
  ``_Isnil == 1``.

* std::unordered_map / set / multimap / multiset (``_Hash`` element chain):
    node ``->_Next``  (singly linked)  and the chain's ``_Mysize`` count.
  We follow ``_Next`` from ``_Myhead->_Next`` exactly ``_Mysize`` times — no
  pointer comparison needed (cdb's pointer cast is unreliable; see eval_ptr).

* std::vector:
    element ``i``: ``_Myfirst[i]``             (typed-pointer indexing by the EE)

The exact compressed-pair nesting varies across MSVC versions, so each family
probes a few candidate prefixes and caches the first the C++ EE resolves.

The traversal algorithms are unit-tested with an injected fake controller
(tests/test_walker.py); the MSVC member paths are confirmed against MSVC 14.44.
"""

from __future__ import annotations

from typing import List, Optional

_MAX_DEPTH = 64    # recursion guard; a balanced tree is ~log2(N) deep
_MAX_VISITS = 8192  # total node-visit cap; bounds work even on a malformed walk

# Candidate prefixes to the value type (_Tree_val / _List_val / _Vector_val).
# MSVC's compressed-pair nesting shifts across versions; we probe and cache.
_TREE_PREFIXES = ("._Mypair._Myval2._Myval2", "._Mypair._Myval2")  # -> _Tree_val
# MSVC unordered_* stores elements in a std::list member named _List; _List_val
# (with _Myhead / _Mysize) sits at _List._Mypair._Myval2.
_UNORD_PREFIXES = ("._List._Mypair._Myval2",                       # -> _List_val
                   "._List._Mypair._Myval2._Myval2",
                   "._Mypair._Myval2._Mypair._Myval2")
_VECTOR_PREFIXES = ("._Mypair._Myval2", "._Mypair._Myval2._Myval2")  # -> _Vector_val


class StlWalker:
    def __init__(self, ctl, cfg):
        self.ctl = ctl
        self.cfg = cfg
        self._budget = _MAX_VISITS
        self._tree_pref = None      # resolved tree prefix
        self._unord_pref = None     # resolved unordered prefix
        self._vec_pref = None       # resolved vector prefix

    # ---- public API ----------------------------------------------------

    def enumerate(self, expr: str, limit: int) -> Optional[List[dict]]:
        for strategy in (self._enum_tree, self._enum_unordered, self._enum_vector):
            try:
                items = strategy(expr, limit)
            except _WalkError:
                items = None
            if items is not None:
                return items
        return None

    def find(self, expr: str, key_expr: str) -> Optional[dict]:
        for strategy in (self._find_tree, self._find_unordered):
            try:
                result = strategy(expr, key_expr)
            except _WalkError:
                result = None
            if result is not None:
                return result
        return None

    # ---- adaptive prefix resolution -----------------------------------

    def _resolve_prefix(self, expr: str, candidates, probe) -> Optional[str]:
        for pref in candidates:
            try:
                if probe(expr, pref):
                    return pref
            except _WalkError:
                continue
        return None

    def _tree_head(self, expr: str) -> str:
        if self._tree_pref is None:
            def probe(e, pref):
                return self.ctl.eval_int(f"({e}){pref}._Myhead->_Isnil") is not None
            self._tree_pref = self._resolve_prefix(expr, _TREE_PREFIXES, probe)
        if self._tree_pref is None:
            raise _WalkError("not an MSVC _Tree")
        return f"({expr}){self._tree_pref}._Myhead"

    def _unord_prefix(self, expr: str) -> str:
        if self._unord_pref is None:
            def probe(e, pref):
                return self.ctl.eval_int(f"({e}){pref}._Mysize") is not None
            self._unord_pref = self._resolve_prefix(expr, _UNORD_PREFIXES, probe)
        if self._unord_pref is None:
            raise _WalkError("not an MSVC _Hash")
        return self._unord_pref

    def _vec_base(self, expr: str) -> str:
        if self._vec_pref is None:
            def probe(e, pref):
                n = self.ctl.eval_int(f"({e}){pref}._Mylast - ({e}){pref}._Myfirst")
                return n is not None
            self._vec_pref = self._resolve_prefix(expr, _VECTOR_PREFIXES, probe)
        if self._vec_pref is None:
            raise _WalkError("not an MSVC vector")
        return f"({expr}){self._vec_pref}"

    # ---- shared helpers ------------------------------------------------

    def _is_set(self, node_expr: str) -> bool:
        from .errors import looks_like_error
        first = self.ctl.eval_text(f"({node_expr})->_Myval.first")
        return looks_like_error(first) or not first.strip()

    def _node_item(self, node_expr: str, is_set: bool) -> dict:
        if is_set:
            return {"value": self.ctl.eval_text(f"({node_expr})->_Myval")}
        return {
            "key": self.ctl.eval_text(f"({node_expr})->_Myval.first"),
            "value": self.ctl.eval_text(f"({node_expr})->_Myval.second"),
        }

    # ---- tree (map / set / multimap / multiset) ------------------------

    def _tree_root(self, expr: str) -> str:
        return f"{self._tree_head(expr)}->_Parent"

    def _enum_tree(self, expr: str, limit: int) -> Optional[List[dict]]:
        root = self._tree_root(expr)
        is_set = self._is_set(root)
        items: List[dict] = []
        self._budget = _MAX_VISITS
        self._inorder(root, 0, limit, is_set, items, collect=True)
        return items

    def _inorder(self, node_expr: str, depth: int, limit: int,
                 is_set: bool, items: List[dict], collect: bool) -> None:
        if self._budget <= 0 or len(items) >= limit or depth > _MAX_DEPTH:
            return
        self._budget -= 1
        if self._is_nil(node_expr):
            return
        self._inorder(f"({node_expr})->_Left", depth + 1, limit, is_set, items, collect)
        if len(items) >= limit:
            return
        if collect:
            items.append(self._node_item(node_expr, is_set))
        self._inorder(f"({node_expr})->_Right", depth + 1, limit, is_set, items, collect)

    def _is_nil(self, node_expr: str) -> bool:
        isnil = self.ctl.eval_int(f"({node_expr})->_Isnil")
        return isnil is None or isnil != 0

    def _find_tree(self, expr: str, key_expr: str) -> Optional[dict]:
        root = self._tree_root(expr)
        if self._is_set(root):
            return None
        found: List[dict] = []
        self._budget = _MAX_VISITS
        self._inorder_find(root, 0, key_expr, found)
        return found[0] if found else None

    def _inorder_find(self, node_expr: str, depth: int, key_expr: str,
                      found: List[dict]) -> None:
        if found or self._budget <= 0 or depth > _MAX_DEPTH:
            return
        self._budget -= 1
        if self._is_nil(node_expr):
            return
        self._inorder_find(f"({node_expr})->_Left", depth + 1, key_expr, found)
        if found:
            return
        eq = self.ctl.eval_int(f"(({node_expr})->_Myval.first) == ({key_expr})")
        if eq == 1:
            found.append(self._node_item(node_expr, is_set=False))
            return
        self._inorder_find(f"({node_expr})->_Right", depth + 1, key_expr, found)

    # ---- unordered (unordered_map / set / multimap / multiset) ---------

    def _enum_unordered(self, expr: str, limit: int) -> Optional[List[dict]]:
        pref = self._unord_prefix(expr)
        head = f"({expr}){pref}._Myhead"
        size = self.ctl.eval_int(f"({expr}){pref}._Mysize") or 0
        first = f"{head}->_Next"
        is_set = self._is_set(first)
        items: List[dict] = []
        node_expr = first
        for _ in range(min(size, limit)):
            items.append(self._node_item(node_expr, is_set))
            node_expr = f"({node_expr})->_Next"
        return items

    def _find_unordered(self, expr: str, key_expr: str) -> Optional[dict]:
        pref = self._unord_prefix(expr)
        head = f"({expr}){pref}._Myhead"
        size = self.ctl.eval_int(f"({expr}){pref}._Mysize") or 0
        first = f"{head}->_Next"
        if self._is_set(first):
            return None
        node_expr = first
        for _ in range(size):
            eq = self.ctl.eval_int(f"(({node_expr})->_Myval.first) == ({key_expr})")
            if eq == 1:
                return self._node_item(node_expr, is_set=False)
            node_expr = f"({node_expr})->_Next"
        return None

    # ---- vector --------------------------------------------------------

    def _enum_vector(self, expr: str, limit: int) -> Optional[List[dict]]:
        base = self._vec_base(expr)
        count = self.ctl.eval_int(f"{base}._Mylast - {base}._Myfirst") or 0
        items: List[dict] = []
        for i in range(min(count, limit)):
            items.append({"value": self.ctl.eval_text(f"{base}._Myfirst[{i}]")})
        return items


class _WalkError(Exception):
    """Raised when an expression is not the MSVC STL shape a strategy expects."""
