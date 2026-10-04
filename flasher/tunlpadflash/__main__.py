"""``python -m tunlpadflash``: no arguments opens the window (ui.py); any
argument runs the command line (cli.py), e.g. ``--list``.

The release program is a windowed program, so Windows gives it no console and
no output streams (``sys.stdout`` is None). When it is started with arguments
it borrows the console of the terminal that started it for its output, or writes
to wherever the output was redirected. The release program is also a one-file
program: the process that runs this code was started by the program's own
launcher, which has no console either, so the terminal is the launcher's
parent. With no terminal to borrow (started from a shortcut, or by another
program), the output goes to ``last-command-output.txt`` in the flasher's
app-data folder. Output problems never stop the command: it still ends with its
exit code, never with an error box.

A terminal does not wait for a windowed program it starts at its prompt, so its
prompt may come back before the output: pipe the output
(``TUNLstack-Pad-Flasher.exe --list | more``) to make it wait. A batch file
(.cmd) waits, and gets the exit code.
"""
import ctypes
import os
import sys
import traceback
from ctypes import wintypes as wt
from typing import Any, Callable, Dict, List, Optional

from . import supportlog

_ATTACH_PARENT_PROCESS = 0xFFFFFFFF
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE = ctypes.c_void_p(-1).value
OUTPUT_FILE = "last-command-output.txt"
# Run by the flasher itself, elevated, with nothing to show: no console borrowed.
_HIDDEN = ("--cycle-port", "--kb16-helper")
EXIT_FAILED = 1                                  # cli.EXIT_FAILED (cli is imported late)


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wt.DWORD), ("cntUsage", wt.DWORD),
                ("th32ProcessID", wt.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                ("th32ModuleID", wt.DWORD), ("cntThreads", wt.DWORD),
                ("th32ParentProcessID", wt.DWORD), ("pcPriClassBase", ctypes.c_long),
                ("dwFlags", wt.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


def _kernel32() -> Any:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.AttachConsole.restype = wt.BOOL
    k32.AttachConsole.argtypes = [wt.DWORD]
    k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    k32.Process32FirstW.restype = wt.BOOL
    k32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    k32.Process32NextW.restype = wt.BOOL
    k32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(_PROCESSENTRY32W)]
    k32.CloseHandle.restype = wt.BOOL
    k32.CloseHandle.argtypes = [wt.HANDLE]
    return k32


def _processes(k32: Any) -> Dict[int, tuple]:
    """pid -> (parent pid, program file name), for every running process."""
    table: Dict[int, tuple] = {}
    snap = k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID_HANDLE:
        return table
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            table[int(entry.th32ProcessID)] = (int(entry.th32ParentProcessID), entry.szExeFile)
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k32.CloseHandle(snap)
    return table


def launcher_parent(table: Dict[int, tuple], pid: int, exe_name: str) -> Optional[int]:
    """The process that started our launcher, when our parent is the one-file
    program's own launcher (the same program file); else None."""
    parent = table.get(pid, (None, ""))[0]
    if parent is None or parent not in table:
        return None
    grandparent, parent_name = table[parent]
    if parent_name.lower() != exe_name.lower() or not grandparent:
        return None
    return grandparent


def _attach_console(k32: Any) -> bool:
    if k32.AttachConsole(_ATTACH_PARENT_PROCESS):
        return True
    try:
        terminal = launcher_parent(_processes(k32), os.getpid(),
                                   os.path.basename(sys.executable))
    except (OSError, AttributeError, ValueError):
        return False
    return bool(terminal) and bool(k32.AttachConsole(terminal))


def _state_dir() -> str:
    from . import backup
    return backup.state_dir()


def _output_file(state_dir: Callable[[], str]) -> Any:
    folder = state_dir()
    os.makedirs(folder, exist_ok=True)
    return open(os.path.join(folder, OUTPUT_FILE), "w", encoding="utf-8", errors="replace",
                buffering=1)


class _Nowhere:
    """Swallows output: the last resort when there is nowhere to write."""

    def write(self, text: str) -> int:
        return len(text)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


def _open_console(name: str, mode: str) -> Any:
    return open(name, mode, encoding="utf-8", errors="replace",
                buffering=1 if "w" in mode else -1)


def borrow_console(k32: Any = None, state_dir: Optional[Callable[[], str]] = None) -> str:
    """Give the command line somewhere to write. Returns where: "inherited"
    (a console, or redirected output), "console" (the terminal's, borrowed),
    "file" (OUTPUT_FILE in the app-data folder) or "nowhere"."""
    if sys.stdout is not None and sys.stderr is not None:
        return "inherited"
    try:
        attached = _attach_console(k32 or _kernel32())
    except (OSError, AttributeError):
        attached = False
    if attached:
        try:
            if sys.stdout is None:
                sys.stdout = _open_console("CONOUT$", "w")
            if sys.stderr is None:
                sys.stderr = _open_console("CONOUT$", "w")
            if sys.stdin is None:
                sys.stdin = _open_console("CONIN$", "r")
            return "console"
        except OSError:
            pass
    try:
        out = _output_file(state_dir or _state_dir)
        where = "file"
    except OSError:
        out = _Nowhere()
        where = "nowhere"
    if sys.stdout is None:
        sys.stdout = out
    if sys.stderr is None:
        sys.stderr = out
    return where


def _report_crash(exc: BaseException) -> None:
    """A bug in the command line: say so where the output goes, never crash."""
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    try:
        sys.stderr.write("Something unexpected went wrong:\n" + text)
        sys.stderr.flush()
    except Exception:  # noqa: BLE001 - nowhere left to say it
        pass


def run(argv: Optional[List[str]] = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if args:
        hidden = any(a.split("=", 1)[0] in _HIDDEN for a in args)
        if not hidden:
            # (The elevated helpers log nothing: the flasher logs what they report.)
            supportlog.write("start", "%s; command line: %s" % (supportlog.versions(),
                                                                 " ".join(args)))
            supportlog.write("output", borrow_console())
        from .cli import main
        try:
            code = main(args)
        except Exception as exc:  # noqa: BLE001 - an exit code, never an error box
            if not hidden:
                supportlog.write("error", supportlog.describe(exc))
            _report_crash(exc)
            code = EXIT_FAILED
        if not hidden:
            supportlog.write("exit", code)
        return code
    supportlog.write("start", "%s; window" % supportlog.versions())
    from .ui import main as window
    return window()


if __name__ == "__main__":
    sys.exit(run())
