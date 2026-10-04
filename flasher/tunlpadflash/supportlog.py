"""A small log for support: what the flasher did, kept in its app-data folder.

``flasher.log`` gets one line per event: the time, the event, a few words.
Events are the session start (versions of the flasher, Python and Windows, and
how it was started), every step of every job with its outcome and technical
detail, errors (with where in the flasher they happened), and the note being
forgotten. It holds no paths: any file or folder path in a message becomes
``<path>``, and the Windows user name becomes ``<user>``. Past ``MAX_BYTES``
the log is renamed ``flasher.log.1`` (replacing the older one), so the two stay
small. Writing the log never stops the flasher: any error writing it is dropped.
"""
from __future__ import annotations

import os
import platform
import re
import sys
import threading
import time
import traceback
from typing import Any, Callable, Optional

LOG_NAME = "flasher.log"
MAX_BYTES = 256 * 1024
MAX_LINE = 2000

# A drive or network path: C:\..., C:/..., \\server\..., up to a quote or line end.
_PATH = re.compile(r"""(?:\b[A-Za-z]:|(?<![\w\\])\\\\(?:\\\\)?[^\\/\s'"]+)"""
                   r"""(?:[\\/]+[^\\/'"\r\n<>|*?:]*)+""")


def scrub(text: Any) -> str:
    """``text`` on one line, with no paths and no user name in it."""
    line = _PATH.sub("<path>", str(text))
    user = os.environ.get("USERNAME", "")
    if len(user) >= 3:
        line = re.sub(r"\b%s\b" % re.escape(user), "<user>", line, flags=re.IGNORECASE)
    line = " | ".join(part.strip() for part in line.splitlines() if part.strip())
    return line[:MAX_LINE]


def describe(exc: BaseException) -> str:
    """An error for the log: its type and words, and where in the flasher it
    happened (file names and lines only, never a folder)."""
    frames = traceback.extract_tb(exc.__traceback__)[-6:]
    where = " <- ".join("%s:%d %s" % (os.path.basename(f.filename), f.lineno, f.name)
                        for f in reversed(frames))
    # where first: a path in the message runs to the end of the line
    return "%s%s: %s" % (type(exc).__name__, (" at " + where) if where else "", exc)


def versions() -> str:
    from . import __version__
    try:
        w = sys.getwindowsversion()
        windows = "%d.%d.%d" % (w.major, w.minor, w.build)
    except AttributeError:
        windows = platform.platform()
    return "flasher %s, Python %s, Windows %s, %s" % (
        __version__, platform.python_version(), windows,
        "release program" if getattr(sys, "frozen", False) else "from source")


class Log:
    def __init__(self, path: Any, max_bytes: int = MAX_BYTES,
                 clock: Callable[[], float] = time.time) -> None:
        self.path = str(path)
        self.max_bytes = max_bytes
        self.clock = clock
        self._lock = threading.Lock()

    def write(self, event: str, text: Any = "") -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.clock()))
        line = "%s  %-8s %s\n" % (stamp, event, scrub(text))
        try:
            with self._lock:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                try:
                    if os.path.getsize(self.path) >= self.max_bytes:
                        os.replace(self.path, self.path + ".1")
                except FileNotFoundError:
                    pass
                with open(self.path, "a", encoding="utf-8", errors="replace") as fh:
                    fh.write(line)
        except Exception:  # noqa: BLE001 - the log must never stop the flasher
            pass


_default: Optional[Log] = None


def default_path() -> str:
    from . import backup
    return os.path.join(backup.state_dir(), LOG_NAME)


def default() -> Optional[Log]:
    """The flasher's log in its app-data folder (None when Windows can't say
    where that is)."""
    global _default
    if _default is None:
        try:
            _default = Log(default_path())
        except OSError:
            return None
    return _default


def write(event: str, text: Any = "") -> None:
    log = default()
    if log is not None:
        log.write(event, text)
