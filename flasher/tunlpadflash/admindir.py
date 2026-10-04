"""A folder only administrators can change, for what the elevated helper runs.

The release program unpacks itself into the user's %TEMP% (PyInstaller's
one-file folder), which every program the user runs can write to. Run elevated
from there, the driver installer could be swapped by another program between
any check and the run. So the elevated helper (adminhelper.py) copies the
installer and its drivers.txt into a new folder made here, checks every copy
against its pinned SHA-256 (bundle.PINNED) after the copy, runs it from there,
and deletes the folder.

The folder is %ProgramData%\\TUNLstack-Pad-Flasher-<32 random hex digits>. It is
created with its access list in one step (no moment with the inherited one):
owner Administrators, and only SYSTEM and Administrators may do anything in it,
not inherited from above. It sits directly under %ProgramData%, which users can
add to but not rename or delete in, so no user-made folder sits between them (a
folder a user made first would be theirs, and would let them move the one inside
away). %ProgramData% comes from Windows' known-folder record, not the
environment, which the user controls. A name that already exists is never
reused.

Only an elevated program can make it (owner Administrators): anywhere else,
``make`` fails and nothing is run.
"""
from __future__ import annotations

import ctypes
import os
import secrets
import shutil
from ctypes import wintypes as wt
from typing import Any, Callable, Mapping, Optional, Sequence, Tuple

from . import bundle

PREFIX = "TUNLstack-Pad-Flasher-"
#: Owner and group Administrators; a protected list (nothing inherited) with
#: full control for SYSTEM and Administrators, passed to every file inside.
SDDL = "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"


class Refused(Exception):
    """A copied file is not the pinned file. Nothing was run; the folder is gone."""


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


class _SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                ("bInheritHandle", wt.BOOL)]


def _program_data_guid() -> _GUID:                          # FOLDERID_ProgramData
    return _GUID(0x62AB5D82, 0xFDC1, 0x4DC3,
                 (ctypes.c_ubyte * 8)(0xA9, 0xDD, 0x07, 0x0D, 0x1D, 0x49, 0x5D, 0x97))


def program_data() -> str:
    """%ProgramData% as Windows records it (never the environment variable)."""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    shell32.SHGetKnownFolderPath.restype = ctypes.c_long
    shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_GUID), wt.DWORD, wt.HANDLE,
                                             ctypes.POINTER(ctypes.c_void_p)]
    ole32.CoTaskMemFree.restype = None
    ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    guid = _program_data_guid()
    out = ctypes.c_void_p()
    hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
    try:
        if hr != 0 or not out.value:
            raise OSError("SHGetKnownFolderPath(ProgramData) failed (0x%08X)" % (hr & 0xFFFFFFFF))
        return ctypes.wstring_at(out.value)
    finally:
        if out.value:
            ole32.CoTaskMemFree(out)


def create_dir(path: str, sddl: str = SDDL) -> None:
    """Create ``path`` with the access list ``sddl`` in one step. OSError when it
    exists already or can't be made (e.g. not elevated: the owner is refused)."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    convert = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.restype = wt.BOOL
    convert.argtypes = [wt.LPCWSTR, wt.DWORD, ctypes.POINTER(ctypes.c_void_p),
                        ctypes.POINTER(wt.ULONG)]
    kernel32.CreateDirectoryW.restype = wt.BOOL
    kernel32.CreateDirectoryW.argtypes = [wt.LPCWSTR, ctypes.POINTER(_SECURITY_ATTRIBUTES)]
    kernel32.LocalFree.restype = ctypes.c_void_p
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    sd = ctypes.c_void_p()
    if not convert(sddl, 1, ctypes.byref(sd), None):              # SDDL_REVISION_1
        err = ctypes.get_last_error()
        raise OSError(err, "the access list could not be built (error %d)" % err)
    try:
        attrs = _SECURITY_ATTRIBUTES(ctypes.sizeof(_SECURITY_ATTRIBUTES), sd, False)
        if not kernel32.CreateDirectoryW(path, ctypes.byref(attrs)):
            err = ctypes.get_last_error()
            raise OSError(err, "%s could not be created (error %d)" % (path, err))
    finally:
        kernel32.LocalFree(sd)


def make(parent: Optional[str] = None, create: Callable[[str], None] = create_dir,
         token: Callable[[], str] = lambda: secrets.token_hex(16)) -> str:
    """A new administrators-only folder: its path. OSError when it can't be made."""
    path = os.path.join(parent or program_data(), PREFIX + token())
    create(path)
    return path


def stage(files: Sequence[Tuple[str, str]], pins: Mapping[str, str] = bundle.PINNED,
          make_dir: Callable[[], str] = make) -> str:
    """Copy each (source path, name) into a new administrators-only folder, then
    check every copy there against ``pins[name]``. Returns the folder. Raises
    Refused (a copy isn't the pinned file, or a name has no pin: the folder is
    removed, nothing runs) or OSError (the folder or a copy couldn't be made)."""
    for _src, name in files:
        if name not in pins or os.path.basename(name) != name:
            raise Refused("%s has no pinned SHA-256" % name)
    folder = make_dir()
    try:
        for src, name in files:
            shutil.copyfile(src, os.path.join(folder, name))
        for _src, name in files:
            got = bundle.sha256_file(os.path.join(folder, name))
            if got != pins[name]:
                raise Refused("%s: SHA-256 is %s, the pin is %s" % (name, got, pins[name]))
    except BaseException:
        remove(folder)
        raise
    return folder


def remove(folder: Any) -> None:
    shutil.rmtree(folder, ignore_errors=True)
