"""The ``map_get`` and ``enumerate`` tools — container access without calling
inlined STL methods.

For std::map / set / multimap / multiset and std::vector we walk the MSVC STL
internal layout directly (see ``stl_walker.py``), which gives precise element
access and single-key lookup. For std::unordered_* (and anything the walker
doesn't recognise) we fall back to cdb's data-model command ``dx`` (NatVis),
which renders the container without any inferior call.

A leading accessor call (e.g. ``Singleton::Instance()->container``) is resolved
via cdb ``.call`` when ``cfg.allow_inferior_calls`` is on (see evaluator).
"""

from __future__ import annotations

import json

from . import formatters
from .cdb_protocol import CdbClosedError
from .errors import classify
from .evaluator import resolve_calls
from .stl_walker import StlWalker
from .watchdog import Watchdog


def _render_items(items, expr: str, kind: str, fmt: str) -> str:
    if fmt == "json":
        return json.dumps(
            {"name": expr, "type": kind, "count": len(items), "items": items},
            ensure_ascii=False, indent=2,
        )
    lines = [f"{expr}  ({kind}, {len(items)} element(s))"]
    for item in items:
        if "key" in item:
            lines.append(f"  [{item['key']}] : {item['value']}")
        else:
            lines.append(f"  - {item['value']}")
    return "\n".join(lines)


def enumerate_container(ctl, cfg, expr: str, limit: int = 100, fmt: str = "text") -> str:
    walker = StlWalker(ctl, cfg)
    depth = max(1, min(cfg.output.max_depth, 6))
    with ctl.query():
        wd = Watchdog(cfg.timeouts.call, ctl.force_break).start()
        try:
            resolved = resolve_calls(ctl, cfg, expr)
            items = walker.enumerate(resolved, limit)
            if items is None:
                raw = ctl.exec_command(f"dx -r{depth} {resolved}", cfg.timeouts.eval)
                kind = "container"
            else:
                raw, kind = None, "container"
        except TimeoutError:
            return f"timed out after {cfg.timeouts.eval:.0f}s"
        except CdbClosedError:
            return "target/debugger session ended unexpectedly"
        finally:
            wd.cancel()

    if not ctl.is_alive():
        return "target/debugger session ended unexpectedly"

    if items is not None:
        return _render_items(items, expr, kind, fmt)

    cleaned = formatters.clean_cdb_output(raw)
    note = classify(raw)
    if fmt == "json":
        body = json.dumps({"name": expr, "type": "container", "value": cleaned},
                          ensure_ascii=False, indent=2)
        return f"{note}\n{body}" if note else body
    body = f"(via dx/NatVis)\n{cleaned or '(empty or not a container)'}"
    return f"{note}\n{body}" if note else body


def map_get(ctl, cfg, map_expr: str, key_expr: str, fmt: str = "text") -> str:
    walker = StlWalker(ctl, cfg)
    with ctl.query():
        wd = Watchdog(cfg.timeouts.call, ctl.force_break).start()
        try:
            resolved = resolve_calls(ctl, cfg, map_expr)
            found = walker.find(resolved, key_expr)
        except TimeoutError:
            return f"timed out after {cfg.timeouts.eval:.0f}s"
        except CdbClosedError:
            return "target/debugger session ended unexpectedly"
        finally:
            wd.cancel()

    if not ctl.is_alive():
        return "target/debugger session ended unexpectedly"

    if found is not None:
        if fmt == "json":
            return json.dumps(
                {"name": map_expr, "type": "map", "key": key_expr,
                 "found": True, "value": found.get("value")},
                ensure_ascii=False, indent=2,
            )
        return f"{map_expr}[{key_expr}] ->\n{found.get('value')}"

    # Walker couldn't resolve it (unordered_*, or key type without ==): fall
    # back to a dx dump so the caller can still locate the key by eye.
    raw, err = _dx_dump(ctl, cfg, resolved)
    if err:
        return err
    cleaned = formatters.clean_cdb_output(raw)
    note = (f"(in-engine single-key lookup unavailable for this container/key "
            f"type; showing the dx dump — locate [{key_expr}] below.)")
    if fmt == "json":
        return json.dumps(
            {"name": map_expr, "type": "map", "key": key_expr,
             "found": False, "value": cleaned},
            ensure_ascii=False, indent=2,
        )
    return f"{note}\n\n{cleaned or '(empty map)'}"


def _dx_dump(ctl, cfg, expr: str):
    depth = max(1, min(cfg.output.max_depth, 6))
    with ctl.query():
        wd = Watchdog(cfg.timeouts.call, ctl.force_break).start()
        try:
            raw = ctl.exec_command(f"dx -r{depth} {expr}", cfg.timeouts.eval)
        except TimeoutError:
            return None, f"timed out after {cfg.timeouts.eval:.0f}s"
        except CdbClosedError:
            return None, "target/debugger session ended unexpectedly"
        finally:
            wd.cancel()
    if not ctl.is_alive():
        return None, "target/debugger session ended unexpectedly"
    return raw, None
