"""The ``evaluate`` tool: validate -> interrupt -> evaluate -> resume.

The expression is passed to cdb's C++ expression evaluator (``??``), so it can
follow pointers and read fields. cdb's ``??`` CANNOT call functions
(``Class::Method()`` errors with "Extra character error"), so a leading
accessor call like ``Singleton::Instance()`` is optionally resolved via cdb
``.call`` (opt-in: it runs target code) and rewritten to member access on the
returned pointer. Inlined STL methods (``map::find`` etc.) still can't be
called — use the container tools.
"""

from __future__ import annotations

import json
import re

from . import formatters
from .cdb_protocol import CdbClosedError
from .errors import QueryError, classify
from .watchdog import Watchdog

# A bare '=' that is not part of ==, !=, <=, >=, +=, etc.
_ASSIGN_RE = re.compile(r"(^|[^=!<>+\-*/%&|^])=(?!=)")
# Tokens that are never side-effect-free.
_BAD_TOKENS = ("++", "--", " new ", " delete ", ".call", " __intrinsic ")

# A leading accessor call: <Callee>(<args>)<rest>, where rest is member access.
_LEADING_CALL_RE = re.compile(r"^([A-Za-z_$][\w:<>~]*)\s*\(([^)]*)\)\s*(.*)$", re.DOTALL)


def validate_readonly(expr: str) -> None:
    """Best-effort guard: reject expressions that obviously write. cdb's C++ EE
    has no hard read-only mode, so this is heuristic plus the tool description."""
    if _ASSIGN_RE.search(expr):
        raise QueryError("read-only violation: assignment '=' is not allowed")
    padded = f" {expr} "
    for bad in _BAD_TOKENS:
        if bad in padded:
            raise QueryError(f"read-only violation: '{bad.strip()}' is not allowed")


def resolve_calls(ctl, cfg, expr: str) -> str:
    """If inferior calls are allowed and ``expr`` starts with an accessor call
    (e.g. ``GameWorld::Instance()->players``), run it via cdb ``.call`` and
    rewrite to member access on the returned pointer
    (``((GameWorld*)0x...)->players``). Otherwise return ``expr`` unchanged.

    Only ONE leading call is resolved — nested calls (``A()->B()``) are not
    flattened; use member access + the container tools instead. Must be called
    with the target stopped (inside a query window)."""
    if not cfg.allow_inferior_calls:
        return expr
    m = _LEADING_CALL_RE.match(expr.strip())
    if not m:
        return expr
    callee, args, rest = m.group(1), m.group(2).strip(), m.group(3).strip()
    # Only member-access (or empty) tails — a '(' tail means a nested call.
    if rest and not (rest.startswith("->") or rest.startswith(".") or rest.startswith("[")):
        return expr
    res = ctl.call_function(callee, args)
    if res is None:
        return expr  # call failed; fall through to ?? (which will diagnose)
    rtype, raddr = res
    if not rest:
        return f"({rtype}){raddr}"
    return f"(({rtype}){raddr}){rest}"


def evaluate(ctl, cfg, expr: str, fmt: str = "text") -> str:
    try:
        validate_readonly(expr)
    except QueryError as exc:
        return exc.message

    with ctl.query():
        watchdog = Watchdog(cfg.timeouts.call, ctl.force_break).start()
        try:
            resolved = resolve_calls(ctl, cfg, expr)
            if fmt == "json":
                depth = max(1, min(cfg.output.max_depth, 6))
                raw = ctl.exec_command(f"dx -r{depth} {resolved}", cfg.timeouts.eval)
                tree = formatters.parse_dx_tree(
                    raw, cfg.output.max_children, root_name=expr)
                body = json.dumps(
                    tree or {"name": expr, "type": "unknown",
                             "value": formatters.clean_cdb_output(raw)},
                    ensure_ascii=False, indent=2,
                )
            else:
                raw = ctl.exec_command(f"?? {resolved}", cfg.timeouts.eval)
                body = formatters.render_text(raw)
        except TimeoutError:
            return (
                f"evaluate timed out after {cfg.timeouts.eval:.0f}s — the "
                "expression may call a function that did not return"
            )
        except CdbClosedError:
            return "target/debugger session ended unexpectedly"
        finally:
            watchdog.cancel()

    if not ctl.is_alive():
        return "target/debugger session ended unexpectedly"

    note = classify(raw)
    return f"{note}\n{body}" if note else body
