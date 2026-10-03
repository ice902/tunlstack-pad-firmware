"""Spike (CV11): copy a .uf2 so its last UF2 sector is the last thing Windows sends.

Not part of the flasher program. Run from the flasher folder, with the CV11
already in flashing mode (drive MT.KEY):

    python -m spike.quiet_copy --drive D:\\ --image ..\\build\\out\\tunlstack-cv11-dev.uf2

or, from normal mode (TUNLstack's firmware on the pad, no other program using it):

    python -m spike.quiet_copy --enter --image ..\\build\\out\\tunlstack-cv11-dev.uf2

What it tests. The CV11's bootloader (a modified uf2-stm32f103 / DAPBoot) resets
30 ms after the last UF2 block lands, with CMD_APP in its boot word, and on that
path jumps straight into the application: no clock setup, no USB disconnect of
its own. The application (QMK) then pulls D+ low for 50 ms and reconnects. With
a plain copy, Windows still has FAT/directory writes (and the flush) in flight
when the pad vanishes; the reconnect then lands in the middle of the storage
stack's error recovery, and the new device is reported as "Unknown USB Device
(Device Descriptor Request Failed)" (Code 43), which Windows never retries.
Hypothesis: with nothing in flight at the reset, the reconnect enumerates.

How: (1) create the file at its final size and flush it (all FAT/directory
writes happen here, before any UF2 block); (2) reopen it write-through and
unbuffered, freeze its timestamps (SetFileTime -1) so closing it writes no
metadata, and write the whole image in one call; (3) close, watch for the pad.

Hazard, read before changing this: the bootloader also resets 500 ms after ANY
accepted UF2 block while the set is incomplete, and jumps into the half-written
application. Never pause between UF2 blocks.
"""
from __future__ import annotations

import argparse
import ctypes
import os
import struct
import sys
import time
from ctypes import wintypes as wt
from typing import Callable, List, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
FLASHER = os.path.dirname(HERE)
if FLASHER not in sys.path:
    sys.path.insert(0, FLASHER)

from tunlpadflash import cv11, devices, ping, winhid  # noqa: E402

UF2_MAGIC0, UF2_MAGIC1, UF2_MAGIC_END = 0x0A324655, 0x9E5D5157, 0x0AB16F30
APP_BASE = 0x08004000
DEST_NAME = "TUNLQ.UF2"

_GENERIC_WRITE = 0x40000000
_CREATE_ALWAYS, _OPEN_EXISTING = 2, 3
_FILE_ATTRIBUTE_NORMAL = 0x80
_FILE_FLAG_WRITE_THROUGH = 0x80000000
_FILE_FLAG_NO_BUFFERING = 0x20000000
_MEM_COMMIT_RESERVE, _MEM_RELEASE, _PAGE_READWRITE = 0x3000, 0x8000, 0x04
_INVALID_HANDLE = ctypes.c_void_p(-1).value


class CopyError(Exception):
    pass


def check_image(data: bytes) -> int:
    """Number of UF2 blocks; raises CopyError unless every block is a well-formed
    UF2 block of one set that stays out of the bootloader's 16 KB."""
    if not data or len(data) % 512:
        raise CopyError("not a whole number of 512-byte UF2 blocks")
    count = len(data) // 512
    for i in range(count):
        blk = data[i * 512:(i + 1) * 512]
        m0, m1, _flags, addr, size, no, total, _fam = struct.unpack("<8I", blk[:32])
        end = struct.unpack("<I", blk[508:512])[0]
        if (m0, m1, end) != (UF2_MAGIC0, UF2_MAGIC1, UF2_MAGIC_END):
            raise CopyError("block %d is not a UF2 block" % i)
        if no != i or total != count:
            raise CopyError("block %d says %d of %d" % (i, no, total))
        if addr < APP_BASE or size > 476:
            raise CopyError("block %d targets 0x%08X (bootloader area or bad size)" % (i, addr))
    return count


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", wt.DWORD), ("dwHighDateTime", wt.DWORD)]


class _K32:
    def __init__(self) -> None:
        k = self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        D, VP = wt.DWORD, ctypes.c_void_p
        k.CreateFileW.restype = wt.HANDLE
        k.CreateFileW.argtypes = [wt.LPCWSTR, D, D, VP, D, D, wt.HANDLE]
        k.SetFilePointerEx.restype = wt.BOOL
        k.SetFilePointerEx.argtypes = [wt.HANDLE, ctypes.c_longlong, VP, D]
        k.SetEndOfFile.restype = wt.BOOL
        k.SetEndOfFile.argtypes = [wt.HANDLE]
        k.FlushFileBuffers.restype = wt.BOOL
        k.FlushFileBuffers.argtypes = [wt.HANDLE]
        k.SetFileTime.restype = wt.BOOL
        k.SetFileTime.argtypes = [wt.HANDLE, VP, VP, VP]
        k.WriteFile.restype = wt.BOOL
        k.WriteFile.argtypes = [wt.HANDLE, VP, D, ctypes.POINTER(D), VP]
        k.CloseHandle.restype = wt.BOOL
        k.CloseHandle.argtypes = [wt.HANDLE]
        k.VirtualAlloc.restype = VP
        k.VirtualAlloc.argtypes = [VP, ctypes.c_size_t, D, D]
        k.VirtualFree.restype = wt.BOOL
        k.VirtualFree.argtypes = [VP, ctypes.c_size_t, D]

    def open(self, path: str, disposition: int, flags: int) -> int:
        h = self.k.CreateFileW(path, _GENERIC_WRITE, 0, None, disposition, flags, None)
        if h in (None, _INVALID_HANDLE):
            raise CopyError("CreateFileW %s failed (error %d)" % (path, ctypes.get_last_error()))
        return h

    def check(self, ok: bool, what: str) -> None:
        if not ok:
            raise CopyError("%s failed (error %d)" % (what, ctypes.get_last_error()))


def quiet_copy(data: bytes, dst: str, say: Callable[[str], None]) -> None:
    k32 = _K32()
    k = k32.k
    t0 = time.monotonic()
    h = k32.open(dst, _CREATE_ALWAYS, _FILE_ATTRIBUTE_NORMAL)
    try:
        k32.check(k.SetFilePointerEx(h, len(data), None, 0), "SetFilePointerEx")
        k32.check(k.SetEndOfFile(h), "SetEndOfFile")
        k32.check(k.FlushFileBuffers(h), "FlushFileBuffers")
    finally:
        k.CloseHandle(h)
    say("  t=%.3fs presized %s to %d bytes (metadata flushed)" % (time.monotonic() - t0, dst,
                                                                 len(data)))
    buf = k.VirtualAlloc(None, len(data), _MEM_COMMIT_RESERVE, _PAGE_READWRITE)
    if not buf:
        raise CopyError("VirtualAlloc failed")
    try:
        ctypes.memmove(buf, data, len(data))
        h = k32.open(dst, _OPEN_EXISTING, _FILE_FLAG_WRITE_THROUGH | _FILE_FLAG_NO_BUFFERING)
        try:
            frozen = _FILETIME(0xFFFFFFFF, 0xFFFFFFFF)       # "don't update on this handle"
            k32.check(k.SetFileTime(h, None, ctypes.byref(frozen), ctypes.byref(frozen)),
                      "SetFileTime")
            done = wt.DWORD(0)
            t1 = time.monotonic()
            ok = k.WriteFile(h, buf, len(data), ctypes.byref(done), None)
            err = 0 if ok else ctypes.get_last_error()
            say("  t=%.3fs WriteFile ok=%s wrote=%d error=%d (%.3fs)"
                % (time.monotonic() - t0, bool(ok), done.value, err, time.monotonic() - t1))
        finally:
            closed = k.CloseHandle(h)
            say("  t=%.3fs CloseHandle ok=%s" % (time.monotonic() - t0, bool(closed)))
    finally:
        k.VirtualFree(buf, 0, _MEM_RELEASE)


def cv11_nodes() -> List[str]:
    return sorted("%04X:%04X" % (d.vid, d.pid) for d in devices.usb_devices()
                  if d.vid in (0x45D4, 0x1209, 0x0000))


def cv11_raw_path() -> Optional[bytes]:
    api = winhid._get_api()
    for p in api.interface_paths():
        if "vid_45d4&pid_1102" not in p.lower():          # never open another pad
            continue
        attrs = api.attributes(p)
        if attrs and attrs[2] == 0xFF60 and attrs[3] == 0x61:
            return p.encode("utf-8")
    return None


def main(argv: Optional[List[str]] = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="python -m spike.quiet_copy")
    ap.add_argument("--drive", help="the CV11's MT.KEY drive, e.g. D:\\ (default: find it)")
    ap.add_argument("--image", required=True)
    ap.add_argument("--enter", action="store_true",
                    help="first send the BOOT command to a CV11 running TUNLstack's "
                         "firmware and wait for its MT.KEY drive")
    ap.add_argument("--watch", type=float, default=30.0)
    args = ap.parse_args(argv)

    def say(line: str) -> None:
        print(line, flush=True)

    try:
        with open(args.image, "rb") as fh:
            data = fh.read()
        n = check_image(data)
        say("image: %d UF2 blocks, %d bytes" % (n, len(data)))
        if args.enter:
            path = cv11_raw_path()
            if path is None:
                raise CopyError("no CV11 (45D4:1102 raw HID) in normal mode")
            probe = ping.probe(path, "cv11")
            if probe.kind != ping.TUNL:
                raise CopyError("the CV11 doesn't answer as TUNLstack's firmware (%s)"
                                % probe.kind)
            say("BOOT: %s" % ping.send_boot(path))
            t0 = time.monotonic()
            while cv11.find_uf2_volume() is None and time.monotonic() - t0 < 20.0:
                time.sleep(0.2)
            say("MT.KEY after %.1fs: %s" % (time.monotonic() - t0, cv11.find_uf2_volume()))
        drive = args.drive or cv11.find_uf2_volume()
        if drive is None:
            raise CopyError("no CV11 flashing-mode drive")
        if not devices.uf2_info_matches(cv11.read_info(drive)):
            raise CopyError("%s is not the CV11's flashing-mode drive" % drive)
        quiet_copy(data, os.path.join(drive, DEST_NAME), say)
    except CopyError as exc:
        say("refused: %s" % exc)
        return 3
    t0 = time.monotonic()
    last = None
    while time.monotonic() - t0 < args.watch:
        nodes = cv11_nodes()
        if nodes != last:
            say("  watch t=%5.1fs %s" % (time.monotonic() - t0, ", ".join(nodes) or "(none)"))
            last = nodes
        path = cv11_raw_path()
        if path is not None:
            time.sleep(1.0)
            probe = ping.probe(path, "cv11")
            say("back in normal mode after %.1fs: PING %s proto=%s"
                % (time.monotonic() - t0, probe.kind, probe.proto))
            return 0
        time.sleep(0.2)
    say("not back after %.0fs: %s" % (args.watch, ", ".join(cv11_nodes()) or "(none)"))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
