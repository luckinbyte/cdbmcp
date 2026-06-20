"""Render cdb output for the MCP client.

cdb's ``??`` (C++ expression evaluator) already produces a WinDbg-style
recursive dump of nested structures and STL containers, so for ``text`` format
we mostly clean up prompt/banner noise. For ``json`` we wrap the value in the
gdbmcp-compatible tree shape ``{name, type, value}`` (v1 keeps ``value`` as the
cleaned text; a richer typed tree is a planned refinement).
"""

from __future__ import annotations

import json
import re

# cdb prompt, e.g. "0:000> " — sometimes mid-line, never newline-terminated.
_PROMPT_RE = re.compile(r"\d+:\d{3}>\s?")
# cdb banner / logo lines we can safely drop.
_NOISE_PREFIXES = (
    "Microsoft (R) Windows",
    "Copyright (c) Microsoft",
    "DBGENG",
)


def clean_cdb_output(raw: str) -> str:
    """Strip prompts, banners and trailing blank lines from cdb output."""
    lines = []
    for line in raw.splitlines():
        stripped = _PROMPT_RE.sub("", line).rstrip()
        if any(line.lstrip().startswith(p) for p in _NOISE_PREFIXES):
            continue
        lines.append(stripped)
    while lines and not lines[-1].strip():
        lines.pop()
    # drop leading blank lines too
    while lines and not lines[0].strip():
        lines.pop(0)
    return "\n".join(lines).strip()


def render_text(raw: str) -> str:
    return clean_cdb_output(raw) or "(no output)"


def _guess_type(text: str) -> str:
    t = text.strip()
    if t in ("true", "false"):
        return "bool"
    if re.fullmatch(r"-?\d+", t):
        return "int"
    if re.fullmatch(r"-?\d+\.\d+", t):
        return "float"
    if re.fullmatch(r"0x[0-9a-fA-F]+", t):
        return "pointer"
    if "\n" in text:
        return "struct"
    return "string"


def render_json(raw: str, expr: str) -> str:
    text = clean_cdb_output(raw)
    node = {"name": expr, "type": _guess_type(text), "value": text}
    return json.dumps(node, ensure_ascii=False, indent=2)


_INT_RE = re.compile(r"-?0x[0-9a-fA-F]+|-?\d+")


def parse_int(text: str):
    """Extract the first integer (hex or decimal) from cdb output, or None."""
    m = _INT_RE.search(text)
    if not m:
        return None
    tok = m.group(0)
    return int(tok, 16) if tok.lower().startswith("0x") else int(tok)


# ---- dx (NatVis) tree parsing -> {name, type, value|children} -------------
# `dx -rN expr` renders a recursive, indentation-structured tree with the
# value, type and (for aggregates) children on successive indented lines:
#   expr  [Type: Player]
#       [+0x000] id   : 1001 [Type: int]
#       [+0x008] name : "player1001" [Type: std::basic_string<...>]
# We parse that into the gdbmcp-style typed tree.

# A dx child line is either "[+0xOFF] name : value [Type: T]" (struct field:
# offset in brackets, name after) or "[key] : value [Type: T]" (projected:
# key in brackets). group2 (optional name) is present only for struct fields.
_DX_NODE_RE = re.compile(
    r"^\[(.*?)\]\s*([A-Za-z_]\w*)?\s*(?::\s*(.*?))?\s*\[Type:\s*(.*?)\]\s*$")
_DX_ROOT_RE = re.compile(r"^(.+?)\s*(?::\s*(.+?))?\s*\[Type:\s*(.+?)\]\s*$")
# STL bookkeeping that's noise in a value tree.
_DX_PRUNE = {
    "<Raw View>", "size", "capacity", "allocator", "comparator",
    "bucket_count", "hash_function", "load_factor", "max_load_factor",
    "_Mypair", "_Eos", "_Bx",
}


def _coerce_dx_value(s):
    """Turn a dx value token into a Python scalar, or None if it's not a leaf
    value (aggregate rendered as a type name / empty)."""
    if s is None:
        return None
    s = s.strip()
    if not s:
        return None
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]                       # string literal
    if s in ("true", "false"):
        return s == "true"
    m = re.match(r"^(\-?\d+)\s+'(.)'$", s)   # char: 112 'p'
    if m:
        return m.group(2)
    if re.fullmatch(r"0x[0-9a-fA-F]+", s):
        return int(s, 16)
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    if re.fullmatch(r"-?\d+\.\d+", s):
        return float(s)
    return None                              # looks like a type name / aggregate


def parse_dx_tree(text: str, max_children: int = 100, root_name: str = None):
    """Parse ``dx -rN`` output into a typed tree
    ``{name, type, value|children}``. Returns None if nothing parsed."""
    root = None
    stack = []  # list of (indent, node)

    def accepts(node):
        # A parent accepts children unless it's a leaf or pruned metadata.
        return node is not None and not node.get("_leaf") and not node.get("_prune")

    for line in text.splitlines():
        if "[Type:" not in line:
            continue
        indent = len(line) - len(line.lstrip(" \t"))
        stripped = line.strip()
        m = _DX_NODE_RE.match(stripped)
        if m:
            bracket, fname, value, typ = m.groups()
            # struct field: name after the bracket; projected: name is the bracket
            name = (fname if fname else bracket).strip()
            value = value.strip() if value else ""
            typ = typ.strip() if typ else ""
        else:
            rm = _DX_ROOT_RE.match(stripped)
            if not rm:
                continue
            name, value, typ = (g.strip() if g else "" for g in rm.groups())
            if root_name is not None:
                name = root_name

        is_string = "basic_string" in typ
        char_index_of_string = is_string and name and name[0].isdigit()
        if name in _DX_PRUNE or char_index_of_string:
            node = {"_prune": True}            # noise: don't attach, don't accept
        elif is_string:
            node = {"name": name, "type": "string",
                    "value": _coerce_dx_value(value) or "", "_leaf": True}
        else:
            v = _coerce_dx_value(value)
            node = {"name": name, "type": typ or "unknown"}
            if v is not None:
                node["value"] = v
                node["_leaf"] = True            # scalar/pointer leaf

        while stack and stack[-1][0] >= indent:
            stack.pop()
        if node.get("_prune"):
            pass  # don't attach metadata
        elif stack and accepts(stack[-1][1]):
            parent = stack[-1][1]
            kids = parent.setdefault("children", [])
            if len(kids) < max_children:
                kids.append(node)
            elif len(kids) == max_children:
                kids.append({"name": "...", "type": "truncated", "_leaf": True})
        elif root is None:
            root = node
        stack.append((indent, node))

    return _finalize(root)


def _finalize(node):
    """Strip helper keys; a node with neither value nor children gets value null."""
    if node is None:
        return None
    for k in ("_leaf", "_prune"):
        node.pop(k, None)
    for c in node.get("children", []):
        _finalize(c)
    if "value" not in node and "children" not in node:
        node["value"] = None
    return node

