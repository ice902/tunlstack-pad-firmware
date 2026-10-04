"""What the flasher saves before the FIRST flash of a stock pad, so it can be undone.

Folder: ``TUNLstack Pad Flasher\\backups`` in the user's local app-data folder
(found through its known-folder id, as the unfinished-flash note is). It is
outside the flasher, so it survives deleting the program. Windows Security's
ransomware protection (Controlled folder access) guards Documents, not this
folder: there it blocks a program it doesn't know, and this one is unsigned.

Earlier builds of the flasher saved to ``Documents\\TUNLstack pad backups``. That
folder is still read, never written, moved or deleted: a backup in either
folder counts, and the newest one is used.

CV11  ``cv11-original-<stamp>.uf2`` - CURRENT.UF2 copied off the pad's
      flashing-mode drive (the only place that image can be read) - plus
      ``cv11-original-<stamp>.uf2.sha256``. YMDK publishes no image, so this
      copy is the only way back.
KB16  ``kb16-original-<stamp>.json`` = {"stock_id": "D010:1601"}.
      Nothing to copy: DOIO publishes its images. The note says which one.
      (FEED:6060, DOIO's older image, is never a KB16 here: devices.py.)

A backup is taken only when none exists for that pad, and files are created
exclusively, so a backup is never overwritten.

The unfinished-flash note (``Journal``) lives in the same app-data folder:
written just before a write starts, cleared once the pad answers afterwards.
It is what lets a later run offer "finish" for a pad that is still in
flashing mode.
"""
from __future__ import annotations

import ctypes
import errno
import json
import os
import time
import uuid
from ctypes import wintypes as wt
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, List, Optional

from . import bundle

DIRNAME = "TUNLstack pad backups"          # the old folder, in Documents: read only
FOLDERID_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"
FOLDERID_LOCAL_APPDATA = "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}"
STATE_DIRNAME = "TUNLstack Pad Flasher"
BACKUPS_DIRNAME = "backups"
JOURNAL_NAME = "in-progress.json"
JOURNAL_MAX_AGE_S = 24 * 3600

KB16_STOCK_IDS = ("D010:1601",)
CURRENT_FILE = "CURRENT.UF2"


# Why a backup couldn't be made (BackupError.kind): the person's next step differs.
BLOCKED = "blocked"      # Windows refused the write (e.g. its ransomware protection)
FULL = "full"            # the disk is full
READ = "read"            # the pad's firmware couldn't be read off its drive
OTHER = "other"

_ERROR_ACCESS_DENIED = 5
_DISK_FULL_ERRORS = (39, 112)       # ERROR_HANDLE_DISK_FULL, ERROR_DISK_FULL


class BackupError(Exception):
    """The backup could not be made. Nothing gets written to the pad."""

    def __init__(self, message: str, kind: str = OTHER) -> None:
        super().__init__(message)
        self.kind = kind


def _write_failure(exc: OSError) -> BackupError:
    winerror = getattr(exc, "winerror", None)
    if isinstance(exc, PermissionError) or winerror == _ERROR_ACCESS_DENIED:
        kind = BLOCKED
    elif exc.errno == errno.ENOSPC or winerror in _DISK_FULL_ERRORS:
        kind = FULL
    else:
        kind = OTHER
    return BackupError(str(exc), kind)


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> _GUID:
    u = uuid.UUID(text)
    g = _GUID()
    g.Data1, g.Data2, g.Data3 = u.time_low, u.time_mid, u.time_hi_version
    for i, b in enumerate(u.bytes[8:]):
        g.Data4[i] = b
    return g


class _ShellApi:
    """SHGetKnownFolderPath on private WinDLL instances."""

    def __init__(self) -> None:
        self.shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        self.ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        fn = self.shell32.SHGetKnownFolderPath
        fn.restype = ctypes.c_long                     # HRESULT
        fn.argtypes = [ctypes.POINTER(_GUID), wt.DWORD, wt.HANDLE,
                       ctypes.POINTER(ctypes.c_void_p)]
        self.ole32.CoTaskMemFree.restype = None
        self.ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]

    def get(self, guid_text: str) -> str:
        guid = _guid(guid_text)
        out = ctypes.c_void_p()
        hr = self.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
        try:
            if hr != 0 or not out.value:
                raise OSError("SHGetKnownFolderPath(%s) failed: 0x%08X" % (guid_text, hr & 0xFFFFFFFF))
            return ctypes.wstring_at(out.value)
        finally:
            if out.value:
                self.ole32.CoTaskMemFree(out)


def known_folder(guid_text: str, api: Any = None) -> str:
    return (api or _ShellApi()).get(guid_text)


def documents_dir(api: Any = None) -> str:
    return known_folder(FOLDERID_DOCUMENTS, api)


def state_dir(local_appdata: Optional[str] = None, api: Any = None) -> str:
    """The flasher's own folder in local app data: backups, the note, the log."""
    base = local_appdata or known_folder(FOLDERID_LOCAL_APPDATA, api)
    return os.path.join(base, STATE_DIRNAME)


def backup_dir(local_appdata: Optional[str] = None, api: Any = None) -> str:
    """Where new backups go."""
    return os.path.join(state_dir(local_appdata, api), BACKUPS_DIRNAME)


def legacy_backup_dir(documents: Optional[str] = None, api: Any = None) -> str:
    """Where earlier builds of the flasher saved backups. Read, never written."""
    return os.path.join(documents or documents_dir(api), DIRNAME)


def legacy_backup_dirs(api: Any = None) -> List[str]:
    """The old folder, when Windows can say where Documents is; else none."""
    try:
        return [legacy_backup_dir(api=api)]
    except OSError:
        return []


def journal_path(local_appdata: Optional[str] = None, api: Any = None) -> str:
    return os.path.join(state_dir(local_appdata, api), JOURNAL_NAME)


def _stamp(now: datetime) -> str:
    return now.strftime("%Y%m%d-%H%M%S")


def _create_exclusive(path: Path, data: bytes) -> None:
    with open(path, "xb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


class BackupStore:
    """The backups folder (new backups go to ``folder``) and the older folders
    that are still read (``legacy``). ``clock`` returns a datetime (tests pin it)."""

    def __init__(self, folder: Any, clock: Callable[[], datetime] = datetime.now,
                 legacy: Any = ()) -> None:
        self.folder = Path(folder)
        self.legacy = tuple(Path(p) for p in legacy if Path(p) != Path(folder))
        self.clock = clock

    @property
    def folders(self) -> List[Path]:
        """Every folder a backup is looked for in, the current one first."""
        return [self.folder] + list(self.legacy)

    def _found(self, pattern: str) -> List[Path]:
        """The matching files in every folder, newest first (each name carries
        the time it was saved)."""
        hits: List[Path] = []
        for folder in self.folders:
            try:
                if folder.is_dir():
                    hits += folder.glob(pattern)
            except OSError:
                continue
        return sorted(hits, key=lambda p: p.name, reverse=True)

    def _free_name(self, prefix: str, suffix: str) -> Path:
        base = "%s-%s" % (prefix, _stamp(self.clock()))
        path = self.folder / (base + suffix)
        n = 2
        while path.exists():
            path = self.folder / ("%s-%d%s" % (base, n, suffix))
            n += 1
        return path

    # -- KB16 --------------------------------------------------------------

    def _kb16_records(self) -> List[Path]:
        return self._found("kb16-original-*.json")

    def kb16_stock_id(self) -> Optional[str]:
        """The stock id in the newest readable KB16 note, or None."""
        for path in self._kb16_records():
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    stock = json.load(fh).get("stock_id")
            except (OSError, ValueError, AttributeError):
                continue
            if stock in KB16_STOCK_IDS:
                return stock
        return None

    def backup_kb16(self, stock_id: str) -> Optional[str]:
        """Write the note, unless one exists. Returns its path, or None if skipped."""
        if stock_id not in KB16_STOCK_IDS:
            raise ValueError("not a KB16 stock id: %r" % (stock_id,))
        if self.kb16_stock_id() is not None:
            return None
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self._free_name("kb16-original", ".json")
            _create_exclusive(path, (json.dumps({"stock_id": stock_id}) + "\n").encode("utf-8"))
        except OSError as exc:
            raise _write_failure(exc) from exc
        return str(path)

    # -- CV11 --------------------------------------------------------------

    def _cv11_images(self) -> List[Path]:
        return self._found("cv11-original-*.uf2")

    @staticmethod
    def _sidecar(path: Path) -> Path:
        return path.with_name(path.name + ".sha256")

    def _cv11_valid(self, path: Path) -> bool:
        try:
            with open(self._sidecar(path), "r", encoding="utf-8") as fh:
                expected = fh.read().split()[0].lower()
            return bundle.sha256_file(str(path)) == expected
        except (OSError, IndexError):
            return False

    def newest_cv11_backup(self) -> Optional[str]:
        """The newest CV11 backup whose .sha256 still matches it, or None."""
        for path in self._cv11_images():
            if self._cv11_valid(path):
                return str(path)
        return None

    def backup_cv11(self, drive_root: str) -> Optional[str]:
        """Copy CURRENT.UF2 off the drive, unless a good backup exists.
        Returns the backup's path, or None if skipped. Raises BackupError."""
        if self.newest_cv11_backup() is not None:
            return None
        src = os.path.join(drive_root, CURRENT_FILE)
        try:
            with open(src, "rb") as fh:
                data = fh.read()
        except OSError as exc:
            raise BackupError("couldn't read %s: %s" % (CURRENT_FILE, exc), READ) from exc
        if not data:
            raise BackupError("%s on the pad is empty" % CURRENT_FILE, READ)
        digest = bundle.sha256_bytes(data)
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self._free_name("cv11-original", ".uf2")
            _create_exclusive(path, data)
            if bundle.sha256_file(str(path)) != digest:
                raise BackupError("the saved copy doesn't match the pad's firmware")
            _create_exclusive(self._sidecar(path),
                              ("%s  %s\n" % (digest, path.name)).encode("utf-8"))
        except OSError as exc:
            raise _write_failure(exc) from exc
        return str(path)

    def has_backup(self, pad: str) -> bool:
        if pad == "kb16":
            return self.kb16_stock_id() is not None
        return self.newest_cv11_backup() is not None


class Journal:
    """The unfinished-flash note: one small JSON file, at most a day old."""

    def __init__(self, path: Any, clock: Callable[[], float] = time.time,
                 max_age_s: float = JOURNAL_MAX_AGE_S) -> None:
        self.path = Path(path)
        self.clock = clock
        self.max_age_s = max_age_s

    def write(self, record: dict) -> None:
        data = dict(record)
        data["started"] = float(self.clock())
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, self.path)

    def read(self) -> Optional[dict]:
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        started = data.get("started")
        if not isinstance(started, (int, float)) or self.clock() - started > self.max_age_s:
            return None
        return data

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
