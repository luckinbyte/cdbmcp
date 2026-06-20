"""FastMCP server registering the evaluate / map_get / enumerate tools.

Tools are registered as closures that capture the singleton ``CdbController``
and ``Config`` created at startup. Tool semantics, signatures and the JSON tree
shape match gdbmcp so an AI client sees the same interface on Windows.
"""

from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from . import container_query, evaluator


_EVAL_DESC = """\
Evaluate a READ-ONLY C++ expression in the attached target process and return
the result. cdb's C++ expression evaluator resolves symbols from the target's
PDB, so the expression can follow pointers, read fields, call out-of-line
accessors (e.g. `World::Instance()->FindPlayer(1001)->hp`) and dump whole
structures/containers.

What works: field/pointer access, out-of-line function calls, whole-struct
dumps (text format). What does NOT: inlined STL methods (`std::map::find`,
`std::vector::operator[]` ...) cannot be called by the evaluator — for those,
use `map_get` / `enumerate`.

Only read-only expressions are accepted (no assignment, ++/--, new/delete). On
any failure the tool returns a plain-language diagnostic string; the server,
debugger and target never crash.

Args:
  expression: a valid C++ expression, e.g. `GameWorld::Instance()->players[1001].hp`
  format: "text" (default, WinDbg-style recursive dump) or "json" ({name,type,value}).
"""

_MAP_GET_DESC = """\
Look up one element by key in an std::map / std::unordered_map / std::multimap /
std::multiset WITHOUT calling any inlined STL method. Returns the container dump
(via dx/NatVis) so the requested key can be located; an in-engine single-key
lookup is planned.

Use a C-style cast for struct keys, e.g. map_get("world->m_players", "(EntityID)1002").

Args:
  map_expr: expression yielding the container.
  key_expr: expression for the key to find.
  format: "text" or "json".
"""

_ENUM_DESC = """\
List up to `limit` elements of any STL container (map/set/multimap/multiset,
unordered_*, vector) via dx/NatVis, with no inferior calls. Map items carry key
and value; vector/set items carry the value.

Args:
  container_expr: expression yielding the container.
  limit: max elements (default 100).
  format: "text" or "json".
"""


def build_server(ctl, cfg) -> FastMCP:
    mcp = FastMCP("cdbmcp")

    @mcp.tool(description=_EVAL_DESC)
    def evaluate(expression: str, format: str = "text") -> str:
        if format not in ("text", "json"):
            format = cfg.output.default_format
        return evaluator.evaluate(ctl, cfg, expression, format)

    @mcp.tool(description=_MAP_GET_DESC)
    def map_get(map_expr: str, key_expr: str, format: str = "text") -> str:
        if format not in ("text", "json"):
            format = cfg.output.default_format
        return container_query.map_get(ctl, cfg, map_expr, key_expr, format)

    @mcp.tool(name="enumerate", description=_ENUM_DESC)
    def enumerate_container(container_expr: str, limit: int = 100, format: str = "text") -> str:
        if format not in ("text", "json"):
            format = cfg.output.default_format
        if limit is None or limit < 0:
            limit = cfg.output.max_children
        return container_query.enumerate_container(ctl, cfg, container_expr, limit, format)

    return mcp
