"""``python -m tunlpadflash``: no arguments opens the window (ui.py); any
argument runs the command line (cli.py), e.g. ``--list``.

The release program is a windowed program, so Windows gives it no console. When
it is started from a terminal with arguments, it borrows that terminal for its
output (or writes to wherever the output was redirected). A terminal does not
wait for a windowed program, so its prompt may come back before the output:
pipe the output (``TUNLstack-Pad-Flasher.exe --list | more``) to make it wait.
"""
import ctypes
import sys
from ctypes import wintypes as wt

_ATTACH_PARENT_PROCESS = 0xFFFFFFFF


def _borrow_console() -> None:
    if sys.stdout is not None and sys.stderr is not None:
        return                                  # a console, or redirected output
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.AttachConsole.restype = wt.BOOL
        k32.AttachConsole.argtypes = [wt.DWORD]
        if not k32.AttachConsole(_ATTACH_PARENT_PROCESS):
            return
    except (OSError, AttributeError):
        return
    if sys.stdout is None:
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
    if sys.stderr is None:
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
    if sys.stdin is None:
        sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")


def run(argv=None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if args:
        _borrow_console()
        from .cli import main
        return main(args)
    from .ui import main as window
    return window()


if __name__ == "__main__":
    sys.exit(run())
