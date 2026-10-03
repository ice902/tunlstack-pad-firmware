"""The DOIO KB16's flashing mode: the Maple/STM32duino bootloader, 1EAF:0003.

Writing uses dfu-util (alt setting 2, the "Upload to Flash 0x8002000" region),
the same command QMK uses for this board:

    dfu-util -a 2 -d 1EAF:0003 -D <file.bin> -R

The bootloader leaves flashing mode on its own after a moment and starts the
firmware again, unless a transfer has begun. So dfu-util is run up to 20
times, 1 second apart, until one attempt catches the bootloader; success is
dfu-util exiting 0. (While the top-left key is held, the pad keeps
re-entering flashing mode, which gives every attempt a chance.)

The bootloader has no Windows driver of its own. dfu-util needs WinUSB bound
to it, once per PC: ``install_driver`` runs the bundled qmk_driver_installer
elevated (one administrator prompt) with a drivers.txt that lists only this
bootloader.

After a download the bootloader waits in dfuMANIFEST-WAIT-RESET and starts the
new firmware only on a USB bus reset (or power-on). ``-R`` asks libusb for that
reset, but with WinUSB libusb can only reset the pipes, so the pad stays in
flashing mode until it is unplugged. ``finish_without_replug`` is the other way
out: one administrator prompt re-runs this flasher as ``--cycle-port``, which
resets the pad's USB port (usbport.py).
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes as wt
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from . import bundle

DFU_DEVICE = "1EAF:0003"
DFU_ALT = "2"
FLASH_TRIES = 20
RETRY_DELAY_S = 1.0
DFU_TIMEOUT_S = 120
LIST_TIMEOUT_S = 20
FOUND_MARK = "found dfu: [1eaf:0003]"

DRIVER_INSTALLED = "installed"
DRIVER_DECLINED = "declined"     # the administrator prompt was answered No
DRIVER_FAILED = "failed"
DRIVER_MISSING = "missing"       # the installer isn't bundled

ELEVATE_RAN = "ran"
ELEVATE_DECLINED = "declined"
ELEVATE_FAILED = "failed"

FINISH_SENT = "sent"             # the port was reset; the new firmware should start
FINISH_DECLINED = "declined"     # the administrator prompt was answered No
FINISH_FAILED = "failed"         # refused or failed; the replug is still needed

INSTALL_TIMEOUT_MS = 5 * 60 * 1000
_ERROR_CANCELLED = 1223
_CREATE_NO_WINDOW = 0x08000000

Runner = Callable[[List[str], float], Tuple[int, str]]


@dataclass(frozen=True)
class FlashResult:
    ok: bool
    attempts: int
    output: str = ""


@dataclass(frozen=True)
class DriverResult:
    status: str                  # DRIVER_*
    ready: bool                  # driver_ready() after the install
    detail: str = ""


def run(argv: List[str], timeout: float) -> Tuple[int, str]:
    """Run a helper program without a console window: (exit code, output)."""
    try:
        proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, timeout=timeout,
                              encoding="utf-8", errors="replace",
                              creationflags=_CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        return -1, str(exc)
    return proc.returncode, proc.stdout or ""


def flash_argv(dfu: str, bin_path: str) -> List[str]:
    return [dfu, "-a", DFU_ALT, "-d", DFU_DEVICE, "-D", bin_path, "-R"]


def driver_ready(dfu: Optional[str] = None, runner: Runner = run,
                 locate: Callable[[], Optional[str]] = bundle.dfu_util) -> bool:
    """True when dfu-util can see the KB16's bootloader (driver bound, pad in
    flashing mode right now)."""
    dfu = dfu or locate()
    if not dfu:
        return False
    _rc, out = runner([dfu, "-l"], LIST_TIMEOUT_S)
    return FOUND_MARK in (out or "").lower()


def flash(bin_path: str, dfu: Optional[str] = None, runner: Runner = run,
          sleep: Callable[[float], None] = time.sleep, tries: int = FLASH_TRIES,
          delay: float = RETRY_DELAY_S,
          on_attempt: Optional[Callable[[int, int], None]] = None,
          locate: Callable[[], Optional[str]] = bundle.dfu_util) -> FlashResult:
    dfu = dfu or locate()
    if not dfu:
        return FlashResult(ok=False, attempts=0,
                           output="dfu-util is missing from this flasher.")
    argv = flash_argv(dfu, bin_path)
    out = ""
    for attempt in range(1, tries + 1):
        if on_attempt is not None:
            on_attempt(attempt, tries)
        rc, out = runner(argv, DFU_TIMEOUT_S)
        if rc == 0:
            return FlashResult(ok=True, attempts=attempt, output=out)
        if attempt < tries:
            sleep(delay)
    return FlashResult(ok=False, attempts=tries, output=out)


class _SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("fMask", wt.ULONG), ("hwnd", wt.HWND),
                ("lpVerb", wt.LPCWSTR), ("lpFile", wt.LPCWSTR),
                ("lpParameters", wt.LPCWSTR), ("lpDirectory", wt.LPCWSTR),
                ("nShow", ctypes.c_int), ("hInstApp", wt.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wt.LPCWSTR),
                ("hkeyClass", wt.HKEY), ("dwHotKey", wt.DWORD),
                ("hIconOrMonitor", wt.HANDLE), ("hProcess", wt.HANDLE)]


_SEE_MASK_NOCLOSEPROCESS = 0x00000040
_SEE_MASK_NOASYNC = 0x00000100
_SEE_MASK_FLAG_NO_UI = 0x00000400
_SW_HIDE = 0
_WAIT_OBJECT_0 = 0


def elevate(exe: str, params: str, cwd: str) -> Tuple[str, Optional[int]]:
    """Run ``exe`` through the administrator prompt and wait for it.
    (ELEVATE_RAN, exit code) | (ELEVATE_DECLINED, None) | (ELEVATE_FAILED, code)."""
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    shell32.ShellExecuteExW.restype = wt.BOOL
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(_SHELLEXECUTEINFOW)]
    k32.WaitForSingleObject.restype = wt.DWORD
    k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k32.GetExitCodeProcess.restype = wt.BOOL
    k32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    k32.CloseHandle.restype = wt.BOOL
    k32.CloseHandle.argtypes = [wt.HANDLE]

    info = _SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = _SEE_MASK_NOCLOSEPROCESS | _SEE_MASK_NOASYNC | _SEE_MASK_FLAG_NO_UI
    info.lpVerb = "runas"
    info.lpFile = exe
    info.lpParameters = params
    info.lpDirectory = cwd
    info.nShow = _SW_HIDE
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.get_last_error()
        if err == _ERROR_CANCELLED:
            return ELEVATE_DECLINED, None
        return ELEVATE_FAILED, err
    if not info.hProcess:
        return ELEVATE_FAILED, None
    try:
        if k32.WaitForSingleObject(info.hProcess, INSTALL_TIMEOUT_MS) != _WAIT_OBJECT_0:
            return ELEVATE_FAILED, None
        code = wt.DWORD(0)
        if not k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code)):
            return ELEVATE_FAILED, None
        return ELEVATE_RAN, int(code.value)
    finally:
        k32.CloseHandle(info.hProcess)


def install_driver(installer: Optional[str] = None, drivers_txt: Optional[str] = None,
                   elevate: Callable[[str, str, str], Tuple[str, Optional[int]]] = elevate,
                   dfu: Optional[str] = None, runner: Runner = run,
                   locate_installer: Callable[[], Optional[str]] = bundle.driver_installer
                   ) -> DriverResult:
    """One administrator prompt: bind WinUSB to 1EAF:0003, then re-check."""
    installer = installer or locate_installer()
    if not installer:
        return DriverResult(DRIVER_MISSING, False,
                            "qmk_driver_installer is missing from this flasher.")
    drivers = os.path.abspath(drivers_txt or bundle.drivers_txt())
    params = '--all --force "%s"' % drivers
    status, code = elevate(installer, params, os.path.dirname(drivers))
    if status == ELEVATE_DECLINED:
        return DriverResult(DRIVER_DECLINED, False)
    if status != ELEVATE_RAN:
        return DriverResult(DRIVER_FAILED, False,
                            "the installer could not start (error %s)" % code)
    ready = driver_ready(dfu=dfu, runner=runner)
    if code != 0:
        return DriverResult(DRIVER_FAILED, ready, "the installer exited with code %s" % code)
    return DriverResult(DRIVER_INSTALLED, ready)


def cycle_port_command(instance_id: str) -> Tuple[str, str, str]:
    """(program, parameters, folder) that re-run this flasher as ``--cycle-port``
    for the bootloader device ``instance_id``."""
    args = ["--cycle-port", instance_id, "--expect", DFU_DEVICE]
    if bundle.frozen():
        return sys.executable, subprocess.list2cmdline(args), os.path.dirname(sys.executable)
    return (sys.executable, subprocess.list2cmdline(["-m", "tunlpadflash"] + args),
            str(bundle.base_dir()))


def finish_without_replug(instance_id: str,
                          elevate: Callable[[str, str, str], Tuple[str, Optional[int]]] = elevate,
                          command: Callable[[str], Tuple[str, str, str]] = cycle_port_command
                          ) -> str:
    """One administrator prompt: reset the USB port the bootloader ``instance_id``
    sits on, so it leaves dfuMANIFEST-WAIT-RESET and starts the new firmware.
    FINISH_SENT | FINISH_DECLINED | FINISH_FAILED. The caller still waits for the
    pad in normal mode, and asks for the replug when it doesn't come back."""
    exe, params, cwd = command(instance_id)
    status, code = elevate(exe, params, cwd)
    if status == ELEVATE_DECLINED:
        return FINISH_DECLINED
    if status != ELEVATE_RAN or code != 0:
        return FINISH_FAILED
    return FINISH_SENT
