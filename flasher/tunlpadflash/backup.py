"""What the flasher saves before the FIRST flash of a stock pad, so it can be undone.

Folder: ``Documents\\TUNLstack pad backups`` (found through the Documents
known-folder id, so a moved Documents folder is honoured). It is outside the
flasher, so it survives deleting the program.

CV11  ``cv11-original-<stamp>.uf2`` - CURRENT.UF2 copied off the pad's
      flashing-mode drive (the only place that image can be read) - plus
      ``cv11-original-<stamp>.uf2.sha256``. YMDK publishes no image, so this
      copy is the only way back.
KB16  ``kb16-original-<stamp>.json`` = {"stock_id": "D010:1601"}.
      Nothing to copy: DOIO publishes its images. The note says which one.
      (FEED:6060, DOIO's older image, is never a KB16 here: devices.py.)

A backup is taken only when none exists for that pad, and files are created
exclusively, so a backup is never overwritten.

The unfinished-flash note (``Journal``) lives in the user's local app-data
folder: written just before a write starts, cleared once the pad answers
afterwards. It is what lets a later run offer "finish" for a pad that is
still in flashing mode.
"""
from __future__ import annotations

import ctypes
import json
import os
import time
import uuid
from ctypes import wintypes as wt
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, List, Optional

from . import bundle

DIRNAME = "TUNLstack pad backups"
FOLDERID_DOCUMENTS = "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"
FOLDERID_LOCAL_APPDATA = "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}"
STATE_DIRNAME = "TUNLstack Pad Flasher"
JOURNAL_NAME = "in-progress.json"
JOURNAL_MAX_AGE_S = 24 * 3600

KB16_STOCK_IDS = ("D010:1601",)
CURRENT_FILE = "CURRENT.UF2"


class BackupError(Exception):
    """The backup could not be made. Nothing gets written to the pad."""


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


def backup_dir(documents: Optional[str] = None, api: Any = None) -> str:
    return os.path.join(documents or documents_dir(api), DIRNAME)


def journal_path(local_appdata: Optional[str] = None, api: Any = None) -> str:
    base = local_appdata or known_folder(FOLDERID_LOCAL_APPDATA, api)
    return os.path.join(base, STATE_DIRNAME, JOURNAL_NAME)


def _stamp(now: datetime) -> str:
    return now.strftime("%Y%m%d-%H%M%S")


def _create_exclusive(path: Path, data: bytes) -> None:
    with open(path, "xb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


class BackupStore:
    """The backups folder. ``clock`` returns a datetime (tests pin it)."""

    def __init__(self, folder: Any, clock: Callable[[], datetime] = datetime.now) -> None:
        self.folder = Path(folder)
        self.clock = clock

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
        if not self.folder.is_dir():
            return []
        return sorted(self.folder.glob("kb16-original-*.json"), reverse=True)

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
            raise BackupError(str(exc)) from exc
        return str(path)

    # -- CV11 --------------------------------------------------------------

    def _cv11_images(self) -> List[Path]:
        if not self.folder.is_dir():
            return []
        return sorted((p for p in self.folder.glob("cv11-original-*.uf2")), reverse=True)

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
            raise BackupError("couldn't read %s: %s" % (CURRENT_FILE, exc)) from exc
        if not data:
            raise BackupError("%s on the pad is empty" % CURRENT_FILE)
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
            raise BackupError(str(exc)) from exc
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
