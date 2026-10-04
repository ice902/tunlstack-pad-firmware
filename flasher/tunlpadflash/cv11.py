"""The YMDK CV11's flashing mode: a removable drive, no driver needed.

Held knob + plug in (or the BOOT command, once TUNLstack's firmware is on the
pad) starts the CV11's UF2 bootloader. Windows shows a drive labelled MT.KEY
with INFO_UF2.TXT and CURRENT.UF2 (the firmware on the pad, readable only
from here). Copying a .uf2 file onto the drive writes the firmware; the pad
restarts as soon as the last block lands and needs one replug to come back.

Finding the drive is the predicate "a removable drive whose root holds
INFO_UF2.TXT", narrowed by devices.uf2_info_matches to the CV11's own
Model/Board-ID lines. The pad itself is identified before it enters flashing
mode: other boards share this bootloader (see devices.py).
"""
from __future__ import annotations

import contextlib
import ctypes
import os
from ctypes import wintypes as wt
from dataclasses import dataclass
from typing import Any, Callable, Iterator, List, Optional

from . import devices
from .devices import Volume

INFO_FILE = "INFO_UF2.TXT"
CURRENT_FILE = "CURRENT.UF2"
INFO_MAX_BYTES = 4096

_DRIVE_REMOVABLE = 2
_SEM_FAILCRITICALERRORS = 0x0001
_SEM_NOOPENFILEERRORBOX = 0x8000
_GENERIC_READ, _GENERIC_WRITE = 0x80000000, 0x40000000
_FILE_SHARE_READ, _FILE_SHARE_WRITE = 0x1, 0x2
_OPEN_EXISTING = 3
_FSCTL_LOCK_VOLUME = 0x00090018
_FSCTL_DISMOUNT_VOLUME = 0x00090020
_IOCTL_STORAGE_MEDIA_REMOVAL = 0x002D4804
_IOCTL_STORAGE_EJECT_MEDIA = 0x002D4808
_INVALID_HANDLE = ctypes.c_void_p(-1).value


@dataclass(frozen=True)
class CopyResult:
    ok: bool
    uncertain: bool = False      # the copy errored as the drive vanished
    error: str = ""


class _DriveApi:
    """Drive letters, drive types and the eject sequence (private WinDLL)."""

    def __init__(self) -> None:
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k = self.k32
        k.GetLogicalDrives.restype = wt.DWORD
        k.GetLogicalDrives.argtypes = []
        k.GetDriveTypeW.restype = wt.UINT
        k.GetDriveTypeW.argtypes = [wt.LPCWSTR]
        k.SetThreadErrorMode.restype = wt.BOOL
        k.SetThreadErrorMode.argtypes = [wt.DWORD, ctypes.POINTER(wt.DWORD)]
        k.CreateFileW.restype = wt.HANDLE
        k.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p,
                                  wt.DWORD, wt.DWORD, wt.HANDLE]
        k.DeviceIoControl.restype = wt.BOOL
        k.DeviceIoControl.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD,
                                      ctypes.c_void_p, wt.DWORD,
                                      ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
        k.CloseHandle.restype = wt.BOOL
        k.CloseHandle.argtypes = [wt.HANDLE]

    @contextlib.contextmanager
    def quiet(self) -> Iterator[None]:
        """No "insert a disk" dialogs while probing drives."""
        old = wt.DWORD(0)
        self.k32.SetThreadErrorMode(_SEM_FAILCRITICALERRORS | _SEM_NOOPENFILEERRORBOX,
                                    ctypes.byref(old))
        try:
            yield
        finally:
            self.k32.SetThreadErrorMode(old.value, None)

    def removable_roots(self) -> List[str]:
        mask = self.k32.GetLogicalDrives()
        roots = []
        for i in range(2, 26):                       # A: and B: are floppy letters
            if mask & (1 << i):
                root = "%s:\\" % chr(ord("A") + i)
                if self.k32.GetDriveTypeW(root) == _DRIVE_REMOVABLE:
                    roots.append(root)
        return roots

    def _ioctl(self, h: int, code: int, inbuf: Any = None, insize: int = 0) -> bool:
        returned = wt.DWORD(0)
        return bool(self.k32.DeviceIoControl(h, code, inbuf, insize, None, 0,
                                             ctypes.byref(returned), None))

    def eject(self, root: str) -> bool:
        """Lock, dismount and eject the volume. Best effort."""
        h = self.k32.CreateFileW("\\\\.\\%s" % root.rstrip("\\"),
                                 _GENERIC_READ | _GENERIC_WRITE,
                                 _FILE_SHARE_READ | _FILE_SHARE_WRITE, None,
                                 _OPEN_EXISTING, 0, None)
        if h in (None, _INVALID_HANDLE):
            return False
        try:
            if not self._ioctl(h, _FSCTL_LOCK_VOLUME):
                return False
            self._ioctl(h, _FSCTL_DISMOUNT_VOLUME)
            allow = ctypes.c_ubyte(0)                # PREVENT_MEDIA_REMOVAL { FALSE }
            self._ioctl(h, _IOCTL_STORAGE_MEDIA_REMOVAL, ctypes.byref(allow), 1)
            return self._ioctl(h, _IOCTL_STORAGE_EJECT_MEDIA)
        finally:
            self.k32.CloseHandle(h)


_api: Optional[_DriveApi] = None


def _get_api(api: Any) -> Any:
    global _api
    if api is not None:
        return api
    if _api is None:
        _api = _DriveApi()
    return _api


def _quiet(api: Any):
    quiet = getattr(api, "quiet", None)
    return quiet() if quiet is not None else contextlib.nullcontext()


def read_info(root: str) -> Optional[str]:
    """INFO_UF2.TXT on ``root`` (at most INFO_MAX_BYTES), or None."""
    path = os.path.join(root, INFO_FILE)
    try:
        if not os.path.isfile(path):
            return None
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return fh.read(INFO_MAX_BYTES)
    except OSError:
        return None


def list_uf2_volumes(api: Any = None) -> List[Volume]:
    """Every removable drive whose root holds INFO_UF2.TXT, with its text."""
    api = _get_api(api)
    out = []
    with _quiet(api):
        for root in api.removable_roots():
            info = read_info(root)
            if info is not None:
                out.append(Volume(root, info))
    return out


def find_uf2_volume(api: Any = None) -> Optional[str]:
    """Root of the first drive that is the CV11's bootloader, or None."""
    for vol in list_uf2_volumes(api):
        if devices.uf2_info_matches(vol.info):
            return vol.root
    return None


def _write_through(dst: str, data: bytes) -> None:
    # The whole image in ONE write call: never chunked, never a progress loop.
    # The CV11's bootloader resets about 0.5 s after the last block it received
    # while the UF2 set is still incomplete, and jumps into the half-written
    # firmware (found in its source for the no-replug work, spike/quiet_copy.py),
    # so the writer must never pause between blocks. tests/test_cv11.py pins this.
    with open(dst, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())


def flash(uf2_path: str, drive: str, api: Any = None,
          writer: Optional[Callable[[str, bytes], None]] = None) -> CopyResult:
    """Copy ``uf2_path`` to the root of ``drive``, then eject (best effort)."""
    with open(uf2_path, "rb") as fh:
        data = fh.read()
    dst = os.path.join(drive, os.path.basename(uf2_path))
    try:
        (writer or _write_through)(dst, data)
    except OSError as exc:
        if not os.path.isdir(drive):
            # The pad restarted as the last block landed and took its drive
            # with it. Whether the write took is proven by the PING later.
            return CopyResult(ok=True, uncertain=True, error=str(exc))
        return CopyResult(ok=False, error=str(exc))
    try:
        _get_api(api).eject(drive)
    except Exception:  # noqa: BLE001 - the pad usually resets before the eject
        pass
    return CopyResult(ok=True)
