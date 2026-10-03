"""Windows HID I/O for the macropad engine (ctypes over setupapi.dll, hid.dll, kernel32.dll).

Exposes exactly what tools/macropad/hid_link.py calls on a HID module:
enumerate(vendor_id=0, product_id=0) -> list[dict], device() -> Device with
open_path / read(length, timeout_ms=0) / write / close. Shared-mode handles,
so a second program (the pad flasher) can still send its reboot command.

WHY: hid_link was written against cython-hidapi (``import hid``), a native
third-party binary the installer must not carry. Windows already ships every
call a raw-HID pad needs, so this module makes them directly. The SetupAPI and
HID structures + declarations follow the set tray/macropad_probe.py proved on
the same pads; that file is never imported here (tools/ never imports tray/).

Overlapped I/O, one read kept in flight
---------------------------------------
The handle is opened FILE_FLAG_OVERLAPPED. ``read()`` starts ONE ReadFile and
waits on its event for ``timeout_ms``. A timeout returns ``[]`` and leaves that
same read in flight, so the next ``read()`` waits on it again: a report that
lands between two calls completes the outstanding read instead of racing a
fresh one, and nothing is lost. Any completion error other than a timeout (the
pad was unplugged, reflashed, reset) RAISES ``OSError`` -- hid_link's reopen
loop keys off that exception.

The read buffer and its OVERLAPPED belong to the kernel while the read is in
flight, so ``close()`` cancels it and WAITS for the cancellation to complete
before releasing either. ``close()`` may run on another thread than ``read()``
(hid_link drops the handle from the loop thread when a write fails while its
reader thread sits in ``read()``): the cancel wakes that read, and the handles
are closed only after every other thread has stepped out of its wait.

Every Win32 call goes through one ``_Api`` object (module-level ``_api``), the
seam tests/test_macropad_winhid.py replaces with a fake. Private
``ctypes.WinDLL`` instances only -- argtypes set on the shared ctypes loader
leak into every other caller in the process (the 2026-06-11 hotkey outage).
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes as wt
from typing import Any, List, Optional, Tuple

GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
FILE_SHARE_READ, FILE_SHARE_WRITE = 0x1, 0x2
OPEN_EXISTING, FILE_FLAG_OVERLAPPED = 3, 0x40000000
ERROR_OPERATION_ABORTED, ERROR_IO_INCOMPLETE, ERROR_IO_PENDING = 995, 996, 997
WAIT_OBJECT_0, WAIT_TIMEOUT, WAIT_FAILED = 0, 0x102, 0xFFFFFFFF
INFINITE = 0xFFFFFFFF
WRITE_TIMEOUT_MS = 1000

#: How long close() waits for another thread's read/write to leave its wait
#: after the cancel. If one is still inside past this, the two handles are left
#: open rather than closed under it (a leak beats a wait on a recycled handle).
CLOSE_DRAIN_S = 2.0

_DIGCF_PRESENT, _DIGCF_DEVICEINTERFACE = 0x02, 0x10
_HIDP_STATUS_SUCCESS = 0x00110000
_INVALID_HANDLE = ctypes.c_void_p(-1).value
# SP_DEVICE_INTERFACE_DETAIL_DATA_W.cbSize: a DWORD plus one WCHAR, padded to
# 8 on x64 (6 on x86). The path string itself starts at byte offset 4.
_DETAIL_CBSIZE = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6
_DETAIL_PATH_OFFSET = 4

#: (buffer, OVERLAPPED) pairs whose read could not be confirmed finished when
#: their device closed (a Win32 wrapper failed mid-close). The kernel may still
#: complete into them, so they are kept alive for the life of the process.
_ORPHANS: List[Tuple[Any, Any]] = []


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", _GUID),
                ("Flags", wt.DWORD), ("Reserved", ctypes.c_void_p)]


class _HIDD_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Size", wt.ULONG), ("VendorID", wt.USHORT),
                ("ProductID", wt.USHORT), ("VersionNumber", wt.USHORT)]


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = [("Usage", wt.USHORT), ("UsagePage", wt.USHORT),
                ("InputReportByteLength", wt.USHORT),
                ("OutputReportByteLength", wt.USHORT),
                ("FeatureReportByteLength", wt.USHORT),
                ("Reserved", wt.USHORT * 17),
                ("NumberLinkCollectionNodes", wt.USHORT),
                ("NumberInputButtonCaps", wt.USHORT),
                ("NumberInputValueCaps", wt.USHORT),
                ("NumberInputDataIndices", wt.USHORT),
                ("NumberOutputButtonCaps", wt.USHORT),
                ("NumberOutputValueCaps", wt.USHORT),
                ("NumberOutputDataIndices", wt.USHORT),
                ("NumberFeatureButtonCaps", wt.USHORT),
                ("NumberFeatureValueCaps", wt.USHORT),
                ("NumberFeatureDataIndices", wt.USHORT)]


class _OVERLAPPED(ctypes.Structure):
    # The Offset/OffsetHigh pair is a union with a PVOID in the SDK header;
    # two DWORDs have the same size and alignment, and HID ignores offsets.
    _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                ("Offset", wt.DWORD), ("OffsetHigh", wt.DWORD),
                ("hEvent", wt.HANDLE)]


def _decl(fn: Any, restype: Any, argtypes: list) -> None:
    fn.restype = restype
    fn.argtypes = argtypes


def _os_error(code: int, what: str) -> OSError:
    """An OSError carrying the Win32 code as ``.winerror``."""
    return ctypes.WinError(code, f"{what}: {ctypes.FormatError(code).strip()}")


class _Api:
    """Every Win32 entry point this module uses. Tests replace module-level _api."""

    def __init__(self) -> None:
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
        self.hid = ctypes.WinDLL("hid", use_last_error=True)
        H, D, B = wt.HANDLE, wt.DWORD, wt.BOOL
        LPDW = ctypes.POINTER(wt.DWORD)
        LPOV = ctypes.POINTER(_OVERLAPPED)
        LPGUID = ctypes.POINTER(_GUID)
        VP = ctypes.c_void_p
        _decl(self.k32.CreateFileW, H, [wt.LPCWSTR, D, D, VP, D, D, H])
        _decl(self.k32.ReadFile, B, [H, VP, D, LPDW, LPOV])
        _decl(self.k32.WriteFile, B, [H, VP, D, LPDW, LPOV])
        _decl(self.k32.CancelIoEx, B, [H, LPOV])
        _decl(self.k32.GetOverlappedResult, B, [H, LPOV, LPDW, B])
        _decl(self.k32.WaitForSingleObject, D, [H, D])
        _decl(self.k32.CreateEventW, H, [VP, B, B, wt.LPCWSTR])
        _decl(self.k32.ResetEvent, B, [H])
        _decl(self.k32.CloseHandle, B, [H])
        _decl(self.setupapi.SetupDiGetClassDevsW, VP, [LPGUID, wt.LPCWSTR, wt.HWND, D])
        _decl(self.setupapi.SetupDiEnumDeviceInterfaces, B,
              [VP, VP, LPGUID, D, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA)])
        _decl(self.setupapi.SetupDiGetDeviceInterfaceDetailW, B,
              [VP, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA), VP, D, LPDW, VP])
        _decl(self.setupapi.SetupDiDestroyDeviceInfoList, B, [VP])
        _decl(self.hid.HidD_GetHidGuid, None, [LPGUID])
        # HidD_* return BOOLEAN (one byte). Left at the ctypes default of c_int,
        # the upper 24 bits of the return register are whatever the callee left
        # there, so a FALSE could read as non-zero.
        _decl(self.hid.HidD_GetAttributes, wt.BOOLEAN,
              [H, ctypes.POINTER(_HIDD_ATTRIBUTES)])
        _decl(self.hid.HidD_GetPreparsedData, wt.BOOLEAN, [H, ctypes.POINTER(VP)])
        _decl(self.hid.HidD_FreePreparsedData, wt.BOOLEAN, [VP])
        _decl(self.hid.HidP_GetCaps, ctypes.c_long,          # NTSTATUS
              [VP, ctypes.POINTER(_HIDP_CAPS)])

    def _last_error(self, what: str) -> OSError:
        return _os_error(ctypes.get_last_error(), what)

    # -- enumeration --------------------------------------------------------

    def interface_paths(self) -> List[str]:
        """Device-interface path of every present HID interface (SetupDi walk)."""
        guid = _GUID()
        self.hid.HidD_GetHidGuid(ctypes.byref(guid))
        devs = self.setupapi.SetupDiGetClassDevsW(
            ctypes.byref(guid), None, None, _DIGCF_PRESENT | _DIGCF_DEVICEINTERFACE)
        if devs in (None, _INVALID_HANDLE):
            raise self._last_error("SetupDiGetClassDevsW")
        paths: List[str] = []
        try:
            idx = 0
            while True:
                ifd = _SP_DEVICE_INTERFACE_DATA()
                ifd.cbSize = ctypes.sizeof(ifd)
                if not self.setupapi.SetupDiEnumDeviceInterfaces(
                        devs, None, ctypes.byref(guid), idx, ctypes.byref(ifd)):
                    break                     # ERROR_NO_MORE_ITEMS: walk done
                idx += 1
                path = self._detail_path(devs, ifd)
                if path:
                    paths.append(path)
        finally:
            self.setupapi.SetupDiDestroyDeviceInfoList(devs)
        return paths

    def _detail_path(self, devs: int, ifd: _SP_DEVICE_INTERFACE_DATA) -> Optional[str]:
        needed = wt.DWORD(0)
        self.setupapi.SetupDiGetDeviceInterfaceDetailW(
            devs, ctypes.byref(ifd), None, 0, ctypes.byref(needed), None)
        if needed.value <= _DETAIL_PATH_OFFSET:
            return None
        buf = ctypes.create_string_buffer(needed.value)
        ctypes.cast(buf, ctypes.POINTER(wt.DWORD))[0] = _DETAIL_CBSIZE
        if not self.setupapi.SetupDiGetDeviceInterfaceDetailW(
                devs, ctypes.byref(ifd), buf, needed.value, None, None):
            return None
        return ctypes.wstring_at(ctypes.addressof(buf) + _DETAIL_PATH_OFFSET)

    def _caps_of(self, h: int) -> Optional[_HIDP_CAPS]:
        preparsed = ctypes.c_void_p()
        if not self.hid.HidD_GetPreparsedData(h, ctypes.byref(preparsed)):
            return None
        try:
            caps = _HIDP_CAPS()
            if self.hid.HidP_GetCaps(preparsed, ctypes.byref(caps)) != _HIDP_STATUS_SUCCESS:
                return None
            return caps
        finally:
            self.hid.HidD_FreePreparsedData(preparsed)

    def attributes(self, path: str) -> Optional[Tuple[int, int, int, int, int, int]]:
        """(vid, pid, usage_page, usage, in_len, out_len) via a zero-access shared open; None on failure."""
        # Access 0 opens even a keyboard or mouse interface Windows keeps for
        # itself -- enough to read attributes and caps, never to do I/O.
        h = self.k32.CreateFileW(path, 0, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                 None, OPEN_EXISTING, 0, None)
        if h in (None, _INVALID_HANDLE):
            return None
        try:
            attrs = _HIDD_ATTRIBUTES()
            attrs.Size = ctypes.sizeof(attrs)
            if not self.hid.HidD_GetAttributes(h, ctypes.byref(attrs)):
                return None
            caps = self._caps_of(h)
            if caps is None:
                return None
            return (attrs.VendorID, attrs.ProductID, caps.UsagePage, caps.Usage,
                    caps.InputReportByteLength, caps.OutputReportByteLength)
        finally:
            self.k32.CloseHandle(h)

    # -- handles ------------------------------------------------------------

    def open_rw(self, path: str) -> int:
        h = self.k32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE,
                                 FILE_SHARE_READ | FILE_SHARE_WRITE, None,
                                 OPEN_EXISTING, FILE_FLAG_OVERLAPPED, None)
        if h in (None, _INVALID_HANDLE):
            raise self._last_error(f"CreateFileW({path!r})")
        return h

    def caps(self, h: int) -> Tuple[int, int]:
        """(InputReportByteLength, OutputReportByteLength) of an open handle."""
        caps = self._caps_of(h)
        if caps is None:
            raise OSError("HID capabilities unreadable (HidD_GetPreparsedData/HidP_GetCaps)")
        return caps.InputReportByteLength, caps.OutputReportByteLength

    def new_event(self) -> int:
        ev = self.k32.CreateEventW(None, True, False, None)   # manual-reset, unsignalled
        if not ev:
            raise self._last_error("CreateEventW")
        return ev

    def new_overlapped(self, ev: int) -> _OVERLAPPED:
        ov = _OVERLAPPED()
        ov.hEvent = ev
        return ov

    def reset(self, ev: int) -> None:
        self.k32.ResetEvent(ev)

    def close(self, h: int) -> None:
        self.k32.CloseHandle(h)

    # -- overlapped I/O -----------------------------------------------------

    def read_start(self, h: int, buf: Any, n: int, ov: _OVERLAPPED) -> Tuple[bool, int]:
        """(True, 0) completed at once; (False, ERROR_IO_PENDING) in flight; else failed."""
        if self.k32.ReadFile(h, buf, n, None, ctypes.byref(ov)):
            return True, 0
        return False, ctypes.get_last_error()

    def write_start(self, h: int, buf: Any, n: int, ov: _OVERLAPPED) -> Tuple[bool, int]:
        if self.k32.WriteFile(h, buf, n, None, ctypes.byref(ov)):
            return True, 0
        return False, ctypes.get_last_error()

    def wait(self, ev: int, ms: int) -> int:
        rc = self.k32.WaitForSingleObject(ev, ms)
        if rc == WAIT_FAILED:
            raise self._last_error("WaitForSingleObject")
        return rc

    def result(self, h: int, ov: _OVERLAPPED, wait: bool) -> Tuple[bool, int, int]:
        """GetOverlappedResult -> (ok, bytes transferred, winerror)."""
        n = wt.DWORD(0)
        if self.k32.GetOverlappedResult(h, ctypes.byref(ov), ctypes.byref(n), bool(wait)):
            return True, n.value, 0
        return False, n.value, ctypes.get_last_error()

    def cancel(self, h: int, ov: Optional[_OVERLAPPED]) -> None:
        """CancelIoEx: one operation, or (ov=None) every one on the handle, any thread."""
        self.k32.CancelIoEx(h, ctypes.byref(ov) if ov is not None else None)


_api: Optional[_Api] = None


def _get_api() -> _Api:
    global _api
    if _api is None:
        _api = _Api()
    return _api


def enumerate(vendor_id: int = 0, product_id: int = 0) -> List[dict]:  # noqa: A001 (hidapi name)
    """One dict per present HID interface; 0 means "any" for vid / pid.

    An interface that cannot be opened (an exclusive owner, a device mid-unplug)
    is skipped, never raised.
    """
    api = _get_api()
    out: List[dict] = []
    for path in api.interface_paths():
        try:
            attrs = api.attributes(path)
        except Exception:
            attrs = None
        if attrs is None:
            continue
        vid, pid, usage_page, usage, _in_len, _out_len = attrs
        if (vendor_id and vid != vendor_id) or (product_id and pid != product_id):
            continue
        out.append({"vendor_id": vid, "product_id": pid, "usage_page": usage_page,
                    "usage": usage, "path": path.encode("utf-8"),
                    "interface_number": -1})
    return out


class Device:
    """One open HID interface. Same call surface as cython-hidapi's ``hid.device``."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._api: Any = None
        self._h: Any = None
        self._ev: Any = None
        self._ov: Any = None
        self._buf: Any = None
        self._in_len = 0
        self._out_len = 0
        self._pending = False      # a ReadFile is in flight
        self._busy = 0             # threads inside a read/write wait
        self._closed = False

    def open_path(self, path: Any) -> None:
        """Open a device-interface path (bytes as enumerate() returns it, or str)."""
        if isinstance(path, (bytes, bytearray)):
            path = bytes(path).decode("utf-8")
        path = str(path)
        with self._cond:
            if self._h is not None and not self._closed:
                raise OSError("HID device already open")
        api = _get_api()
        h = api.open_rw(path)
        try:
            in_len, out_len = api.caps(h)
            ev = api.new_event()
        except BaseException:
            api.close(h)
            raise
        with self._cond:
            self._api, self._h, self._ev = api, h, ev
            self._ov = api.new_overlapped(ev)
            self._in_len, self._out_len = int(in_len), int(out_len)
            self._buf = ctypes.create_string_buffer(max(self._in_len, 1))
            self._pending = False
            self._closed = False

    def _live(self) -> Tuple[Any, Any]:
        if self._closed or self._h is None:
            raise OSError("HID device is not open")
        return self._api, self._h

    def read(self, length: int, timeout_ms: int = 0) -> List[int]:
        """Up to ``length`` payload bytes of one input report, report ID stripped.

        ``timeout_ms <= 0`` blocks until a report arrives (cython-hidapi's
        behaviour for its default); otherwise ``[]`` after that many ms, with
        the read left in flight for the next call.
        """
        ms = int(timeout_ms) if timeout_ms and timeout_ms > 0 else INFINITE
        with self._cond:
            api, h = self._live()
            if not self._pending:
                api.reset(self._ev)
                ok, err = api.read_start(h, self._buf, self._in_len, self._ov)
                if not ok and err != ERROR_IO_PENDING:
                    raise _os_error(err, "ReadFile")
                self._pending = True
            ev = self._ev
            self._busy += 1
        try:
            rc = api.wait(ev, ms)
        finally:
            with self._cond:
                self._busy -= 1
                self._cond.notify_all()
        with self._cond:
            if self._closed:
                raise OSError("HID device closed during read")
            if rc == WAIT_TIMEOUT or not self._pending:
                return []
            ok, n, err = api.result(h, self._ov, False)
            if not ok:
                if err == ERROR_IO_INCOMPLETE:
                    return []                  # not finished after all: still in flight
                self._pending = False
                raise _os_error(err, "ReadFile")
            self._pending = False
            data = self._buf.raw[:n]
        return list(data[1:1 + max(0, int(length))])

    def write(self, buf: Any) -> int:
        """Send one output report, padded / truncated to OutputReportByteLength."""
        data = bytes(buf)
        with self._cond:
            api, h = self._live()
            out_len = self._out_len
            self._busy += 1
        try:
            payload = data[:out_len].ljust(out_len, b"\x00")
            cbuf = (ctypes.c_char * out_len).from_buffer_copy(payload)
            ev = api.new_event()
            try:
                ov = api.new_overlapped(ev)
                ok, err = api.write_start(h, cbuf, out_len, ov)
                if not ok and err != ERROR_IO_PENDING:
                    raise _os_error(err, "WriteFile")
                rc = None
                try:
                    rc = api.wait(ev, WRITE_TIMEOUT_MS)
                finally:
                    if rc != WAIT_OBJECT_0:
                        # Cancel, then WAIT for the cancel: cbuf and ov must
                        # outlive the kernel's last touch of them.
                        api.cancel(h, ov)
                        api.result(h, ov, True)
                if rc != WAIT_OBJECT_0:
                    raise OSError(f"WriteFile timed out after {WRITE_TIMEOUT_MS} ms")
                ok, n, err = api.result(h, ov, False)
                if not ok:
                    raise _os_error(err, "WriteFile")
                return n
            finally:
                api.close(ev)
        finally:
            with self._cond:
                self._busy -= 1
                self._cond.notify_all()

    def close(self) -> None:
        """Idempotent; cancels an in-flight read and waits for it; never raises."""
        try:
            self._close()
        except Exception:
            pass

    def _close(self) -> None:
        with self._cond:
            if self._closed or self._h is None:
                self._closed = True
                return
            self._closed = True
            api, h = self._api, self._h
            try:
                if self._pending or self._busy:
                    api.cancel(h, None)
                if self._pending:
                    api.result(h, self._ov, True)
                    self._pending = False
            except Exception:
                pass                               # parked below, never freed
            drained = self._cond.wait_for(lambda: self._busy == 0, timeout=CLOSE_DRAIN_S)
            if self._pending:
                _ORPHANS.append((self._buf, self._ov))
            ev = self._ev
            self._buf = self._ov = self._ev = self._h = None
            self._pending = False
            if not drained:
                return
            for handle in (ev, h):
                try:
                    api.close(handle)
                except Exception:
                    pass


def device() -> Device:
    return Device()


__all__ = ["enumerate", "device", "Device", "WRITE_TIMEOUT_MS"]
