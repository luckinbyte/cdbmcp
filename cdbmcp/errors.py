"""Error types and classification for cdbmcp."""

from __future__ import annotations

from typing import Optional


class QueryError(Exception):
    """A user-facing error in a tool call (bad expression, read-only violation).

    The ``message`` is returned verbatim to the MCP client as the tool result.
    """

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class CdbError(Exception):
    """A failure in the cdb subprocess (launch, attach, session ended)."""


# Substrings in cdb output that indicate the expression itself failed (not a
# transport problem). Used to prepend a friendlier note when cdb's raw text is
# cryptic.
_ERROR_MARKERS = (
    "syntax error",
    "could not be evaluated",
    "couldn't resolve",
    "unable to evaluate",
    "no symbolic information",
    "cannot find",
    "is not a member",
    "operator not found",
    "idk",  # placeholder, never matches
)


def classify(raw: str) -> Optional[str]:
    """Return a short human note if cdb output looks like an expression error."""
    low = raw.lower()
    for marker in _ERROR_MARKERS:
        if marker in low:
            return f"the target could not resolve the expression ({marker.strip()})"
    return None


def looks_like_error(raw: str) -> bool:
    """True if cdb output is an error/no-such-member diagnostic rather than a
    value. Used by the typed-eval primitives to bail (return None) when a member
    path doesn't resolve, so a strategy can yield to the next one."""
    if not raw:
        return False
    low = raw.lower()
    if "error" in low:
        return True
    return any(marker in low for marker in _ERROR_MARKERS)
