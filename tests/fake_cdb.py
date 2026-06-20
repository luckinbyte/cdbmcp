"""A minimal fake cdb for testing the controller/protocol.

It speaks cdbmcp's sentinel protocol over stdin/stdout: a line of the form
`<cmd> ; .echo <token>` is answered with some canned output for <cmd> followed
by the bare `<token>` line. A leading Ctrl-Break byte (0x03) is stripped. This
models the happy path of a resident cdb session without needing cdb installed.
"""

import sys

# When cdbmcp drives us with console-interrupt enabled, it sends our process
# group a Ctrl-Break to "stop the running target". The fake isn't a real
# debugger, so just ignore console control events and keep serving.
if sys.platform == "win32":
    import ctypes
    _Handler = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)

    def _ignore(_ctrl):
        return 1  # handled -> don't terminate on Ctrl-C / Ctrl-Break

    # Keep a module-level reference so the callback isn't garbage-collected
    # before a Ctrl-Break arrives (would crash the fake).
    _handler_ref = _Handler(_ignore)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(_handler_ref, True)


def _render(expr: str) -> str:
    # Canned answers keyed on fragments an AI would actually write.
    # Walker-internal member-access probes (MSVC STL paths) are not modelled
    # here, so return nothing -> the walker bails and the caller falls back to
    # dx/NatVis, which IS modelled below.
    if any(p in expr for p in ("_Mypair", "_Myhead", "_Myval2", "_Myfirst", "_Mylast")):
        return ""
    if "hp" in expr:
        return "102"
    if "value" in expr:
        return "999"
    if "name" in expr:
        return '"player1001"'
    if "players" in expr or "items" in expr or "vector" in expr:
        return "[0] : 1001\n    [1] : 1002"
    return "0"


def main() -> None:
    for raw in sys.stdin:
        line = raw.replace("\x03", "").rstrip("\n")
        idx = line.rfind(" ; .echo ")
        if idx >= 0:
            cmd = line[:idx].strip()
            token = line[idx + len(" ; .echo "):].strip()
        else:
            cmd, token = line.strip(), None

        if cmd.startswith("?? "):
            sys.stdout.write(_render(cmd[3:]) + "\n")
        elif cmd.startswith("dx "):
            # Emit a dx/NatVis-style line so the json tree parser has
            # [Type: ...] markers and a value to chew on.
            if "hp" in cmd:
                sys.stdout.write("expr : 102 [Type: int]\n")
            else:
                sys.stdout.write("expr  [Type: struct]\n")
                sys.stdout.write('    [+0x000] id   : 1001 [Type: int]\n')
                sys.stdout.write('    [+0x008] name : "player1001" [Type: std::basic_string<char>]\n')
        elif cmd.startswith(".echo "):
            # initial-attach sync, and the interrupt-landed sentinel
            sys.stdout.write(cmd[len(".echo "):].strip() + "\n")
        # "sxn eh" / "g" -> no output

        if token:
            sys.stdout.write(token + "\n")
        sys.stdout.flush()

        if cmd == "qd":
            return


if __name__ == "__main__":
    main()
