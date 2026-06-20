"""cdbmcp — Windows resident-cdb MCP server for read-only C++ memory inspection.

A faithful Windows port of the gdbmcp concept: a standalone MCP server that
attaches to a running C++ process (via a resident cdb.exe subprocess) and
exposes three tools — ``evaluate``, ``map_get``, ``enumerate`` — to inspect the
target's live memory. Zero source-level intrusion; the AI writes the field/path
it wants as a C++ expression, cdbmcp passes it verbatim to cdb, which resolves
symbols from the target's PDB and returns the value.
"""

__version__ = "0.1.0"
