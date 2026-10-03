"""Reset the USB port one device sits on, so it is enumerated again with no cable
replug. Needs an administrator (Windows 8 and later).

Why the KB16 needs this: after a download, its bootloader (STM32duino/Maple)
waits in dfuMANIFEST-WAIT-RESET and starts the new firmware only on a USB bus
reset. ``dfu-util -R`` asks libusb for that reset, but with the WinUSB driver
libusb can only reset the pipes, so no bus reset ever reaches the pad.

``IOCTL_USB_HUB_CYCLE_PORT``, sent to the parent hub for the device's port, makes
the hub driver report the device gone and enumerate the port again, which begins
with a port reset. It does not switch the port's power off: the pad's chip keeps
running and sees a bus reset.

Safety: the port is reset only when the hub reports, on that port, the device
identity the caller expects, and never when it holds a DOIO pad in normal mode.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes as wt
from dataclasses import dataclass
from typing import Any, List, Optional, Tuple

DOIO_APP_VID = 0xD010

CYCLED = 0          # exit codes of cycle_instance (and --cycle-port)
REFUSED = 3
FAILED = 4

STATUS_NONE = 0     # USB_CONNECTION_STATUS values the checks use
STATUS_CONNECTED = 1


class PortError(Exception):
    """The port was not reset. The message says why."""


@dataclass(frozen=True)
class PortTarget:
    instance_id: str
    hub_instance_id: str
    hub_path: str
    port: int
    location: str


@dataclass(frozen=True)
class PortState:
    vid: int
    pid: int
    status: int                  # USB_CONNECTION_STATUS
    speed: int = 0
    address: int = 0


def parse_location(text: str) -> Optional[int]:
    """The port number in a location string like "Port_#0003.Hub_#0003"."""
    for part in (text or "").split("."):
        if part.lower().startswith("port_#"):
            try:
                return int(part[6:])
            except ValueError:
                return None
    return None


def check_port(state: PortState, expect: Optional[Tuple[int, int]]) -> None:
    """Raise PortError unless resetting the port holding ``state`` is wanted."""
    if state.vid == DOIO_APP_VID:
        raise PortError("the port holds a DOIO device in normal mode (%04X:%04X)"
                        % (state.vid, state.pid))
    if state.status == STATUS_NONE:
        raise PortError("the hub reports nothing connected on that port")
    if expect is not None and (state.vid, state.pid) != tuple(expect):
        raise PortError("the port holds %04X:%04X, not %04X:%04X"
                        % (state.vid, state.pid, expect[0], expect[1]))


# -- Windows --------------------------------------------------------------------------

class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


def _hub_guid() -> _GUID:                               # GUID_DEVINTERFACE_USB_HUB
    return _GUID(0xF18A0E88, 0xC30C, 0x11D0,
                 (ctypes.c_ubyte * 8)(0x88, 0x15, 0x00, 0xA0, 0xC9, 0x06, 0xBE, 0xD8))


def _ctl(function: int) -> int:                 # CTL_CODE(FILE_DEVICE_USB, fn, BUFFERED, ANY)
    return (0x22 << 16) | (function << 2)


IOCTL_USB_GET_NODE_INFORMATION = _ctl(258)
IOCTL_USB_HUB_CYCLE_PORT = _ctl(273)
IOCTL_USB_GET_NODE_CONNECTION_INFORMATION_EX = _ctl(274)

_CR_SUCCESS = 0
_CM_DRP_LOCATION_INFORMATION = 0x0E
_CM_DRP_ADDRESS = 0x1D
_CM_GET_DEVICE_INTERFACE_LIST_PRESENT = 0
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_WRITE = 0x2
_OPEN_EXISTING = 3
_ERROR_ACCESS_DENIED = 5
_INVALID_HANDLE = ctypes.c_void_p(-1).value


class _DeviceDescriptor(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("bLength", ctypes.c_ubyte), ("bDescriptorType", ctypes.c_ubyte),
                ("bcdUSB", ctypes.c_ushort), ("bDeviceClass", ctypes.c_ubyte),
                ("bDeviceSubClass", ctypes.c_ubyte), ("bDeviceProtocol", ctypes.c_ubyte),
                ("bMaxPacketSize0", ctypes.c_ubyte), ("idVendor", ctypes.c_ushort),
                ("idProduct", ctypes.c_ushort), ("bcdDevice", ctypes.c_ushort),
                ("iManufacturer", ctypes.c_ubyte), ("iProduct", ctypes.c_ubyte),
                ("iSerialNumber", ctypes.c_ubyte), ("bNumConfigurations", ctypes.c_ubyte)]


class _ConnectionInfoEx(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("ConnectionIndex", ctypes.c_ulong), ("DeviceDescriptor", _DeviceDescriptor),
                ("CurrentConfigurationValue", ctypes.c_ubyte), ("Speed", ctypes.c_ubyte),
                ("DeviceIsHub", ctypes.c_ubyte), ("DeviceAddress", ctypes.c_ushort),
                ("NumberOfOpenPipes", ctypes.c_ulong), ("ConnectionStatus", ctypes.c_ulong),
                ("PipeList", ctypes.c_ubyte * (11 * 32))]


class _NodeInformation(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("NodeType", ctypes.c_ulong), ("bDescriptorLength", ctypes.c_ubyte),
                ("bDescriptorType", ctypes.c_ubyte), ("bNumberOfPorts", ctypes.c_ubyte),
                ("wHubCharacteristics", ctypes.c_ushort),
                ("bPowerOnToPowerGood", ctypes.c_ubyte), ("bHubControlCurrent", ctypes.c_ubyte),
                ("bRemoveAndPowerMask", ctypes.c_ubyte * 64),
                ("HubIsBusPowered", ctypes.c_ubyte)]


class _CyclePortParams(ctypes.Structure):
    _fields_ = [("ConnectionIndex", ctypes.c_ulong), ("StatusReturned", ctypes.c_ulong)]


class Win:
    """cfgmgr32 / kernel32 / shell32 on private WinDLL instances."""

    def __init__(self) -> None:
        self.cfg = ctypes.WinDLL("cfgmgr32", use_last_error=True)
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.sh32 = ctypes.WinDLL("shell32", use_last_error=True)
        D, U, P, VP = wt.DWORD, wt.ULONG, ctypes.POINTER, ctypes.c_void_p
        c = self.cfg
        c.CM_Locate_DevNodeW.restype = D
        c.CM_Locate_DevNodeW.argtypes = [P(D), wt.LPCWSTR, U]
        c.CM_Get_Parent.restype = D
        c.CM_Get_Parent.argtypes = [P(D), D, U]
        c.CM_Get_Device_IDW.restype = D
        c.CM_Get_Device_IDW.argtypes = [D, wt.LPWSTR, U, U]
        c.CM_Get_DevNode_Status.restype = D
        c.CM_Get_DevNode_Status.argtypes = [P(U), P(U), D, U]
        c.CM_Get_DevNode_Registry_PropertyW.restype = D
        c.CM_Get_DevNode_Registry_PropertyW.argtypes = [D, U, P(U), VP, P(U), U]
        c.CM_Get_Device_Interface_List_SizeW.restype = D
        c.CM_Get_Device_Interface_List_SizeW.argtypes = [P(U), P(_GUID), wt.LPCWSTR, U]
        c.CM_Get_Device_Interface_ListW.restype = D
        c.CM_Get_Device_Interface_ListW.argtypes = [P(_GUID), wt.LPCWSTR, VP, U, U]
        k = self.k32
        k.CreateFileW.restype = wt.HANDLE
        k.CreateFileW.argtypes = [wt.LPCWSTR, D, D, VP, D, D, wt.HANDLE]
        k.DeviceIoControl.restype = wt.BOOL
        k.DeviceIoControl.argtypes = [wt.HANDLE, D, VP, D, VP, D, P(D), VP]
        k.CloseHandle.restype = wt.BOOL
        k.CloseHandle.argtypes = [wt.HANDLE]
        self.sh32.IsUserAnAdmin.restype = wt.BOOL
        self.sh32.IsUserAnAdmin.argtypes = []

    def is_admin(self) -> bool:
        return bool(self.sh32.IsUserAnAdmin())

    def locate(self, instance_id: str) -> int:
        inst = wt.DWORD(0)
        cr = self.cfg.CM_Locate_DevNodeW(ctypes.byref(inst), instance_id, 0)
        if cr != _CR_SUCCESS:
            raise PortError("device %s is not present (CR 0x%X)" % (instance_id, cr))
        return inst.value

    def device_id(self, devinst: int) -> str:
        buf = ctypes.create_unicode_buffer(512)
        cr = self.cfg.CM_Get_Device_IDW(devinst, buf, 512, 0)
        if cr != _CR_SUCCESS:
            raise PortError("CM_Get_Device_IDW failed (CR 0x%X)" % cr)
        return buf.value

    def parent(self, devinst: int) -> int:
        out = wt.DWORD(0)
        cr = self.cfg.CM_Get_Parent(ctypes.byref(out), devinst, 0)
        if cr != _CR_SUCCESS:
            raise PortError("CM_Get_Parent failed (CR 0x%X)" % cr)
        return out.value

    def problem(self, devinst: int) -> Optional[int]:
        st, prob = wt.ULONG(0), wt.ULONG(0)
        cr = self.cfg.CM_Get_DevNode_Status(ctypes.byref(st), ctypes.byref(prob), devinst, 0)
        return prob.value if cr == _CR_SUCCESS else None

    def _reg_prop(self, devinst: int, prop: int) -> Optional[bytes]:
        kind, size = wt.ULONG(0), wt.ULONG(1024)
        buf = ctypes.create_string_buffer(1024)
        cr = self.cfg.CM_Get_DevNode_Registry_PropertyW(devinst, prop, ctypes.byref(kind),
                                                        buf, ctypes.byref(size), 0)
        return buf.raw[:size.value] if cr == _CR_SUCCESS else None

    def address(self, devinst: int) -> Optional[int]:
        raw = self._reg_prop(devinst, _CM_DRP_ADDRESS)
        return int.from_bytes(raw[:4], "little") if raw and len(raw) >= 4 else None

    def location(self, devinst: int) -> str:
        raw = self._reg_prop(devinst, _CM_DRP_LOCATION_INFORMATION)
        return raw.decode("utf-16-le", errors="replace").rstrip("\x00") if raw else ""

    def hub_paths(self, hub_instance_id: str) -> List[str]:
        size = wt.ULONG(0)
        guid = _hub_guid()
        cr = self.cfg.CM_Get_Device_Interface_List_SizeW(
            ctypes.byref(size), ctypes.byref(guid), hub_instance_id,
            _CM_GET_DEVICE_INTERFACE_LIST_PRESENT)
        if cr != _CR_SUCCESS or size.value <= 1:
            return []
        buf = ctypes.create_unicode_buffer(size.value)
        cr = self.cfg.CM_Get_Device_Interface_ListW(ctypes.byref(guid), hub_instance_id, buf,
                                                    size.value,
                                                    _CM_GET_DEVICE_INTERFACE_LIST_PRESENT)
        if cr != _CR_SUCCESS:
            return []
        raw = ctypes.wstring_at(ctypes.addressof(buf), size.value)
        return [p for p in raw.split("\x00") if p]

    def open_hub(self, path: str) -> Any:
        h = self.k32.CreateFileW(path, _GENERIC_WRITE, _FILE_SHARE_WRITE, None,
                                 _OPEN_EXISTING, 0, None)
        if h in (None, _INVALID_HANDLE):
            raise PortError("cannot open the hub %s (error %d)" % (path, ctypes.get_last_error()))
        return h

    def close(self, h: Any) -> None:
        self.k32.CloseHandle(h)

    def _ioctl(self, h: Any, code: int, buf: Any) -> Tuple[bool, int]:
        returned = wt.DWORD(0)
        ok = self.k32.DeviceIoControl(h, code, ctypes.byref(buf), ctypes.sizeof(buf),
                                      ctypes.byref(buf), ctypes.sizeof(buf),
                                      ctypes.byref(returned), None)
        return bool(ok), (0 if ok else ctypes.get_last_error())

    def hub_info(self, h: Any) -> Optional[Tuple[int, int]]:
        """(number of ports, wHubCharacteristics)."""
        info = _NodeInformation()
        ok, _err = self._ioctl(h, IOCTL_USB_GET_NODE_INFORMATION, info)
        return (info.bNumberOfPorts, info.wHubCharacteristics) if ok else None

    def port_state(self, h: Any, port: int) -> Optional[PortState]:
        info = _ConnectionInfoEx()
        info.ConnectionIndex = port
        ok, _err = self._ioctl(h, IOCTL_USB_GET_NODE_CONNECTION_INFORMATION_EX, info)
        if not ok:
            return None
        d = info.DeviceDescriptor
        return PortState(d.idVendor, d.idProduct, info.ConnectionStatus, info.Speed,
                         info.DeviceAddress)

    def cycle(self, h: Any, port: int) -> Tuple[bool, int]:
        return self._ioctl(h, IOCTL_USB_HUB_CYCLE_PORT, _CyclePortParams(port, 0))


def resolve(instance_id: str, win: Any = None) -> PortTarget:
    """The parent hub, its device path and the port of a present device."""
    win = win or Win()
    devinst = win.locate(instance_id)
    hub_id = win.device_id(win.parent(devinst))
    paths = win.hub_paths(hub_id)
    if len(paths) != 1:
        raise PortError("the parent %s is not one USB hub (%d hub interfaces)"
                        % (hub_id, len(paths)))
    port = win.address(devinst)
    loc = win.location(devinst)
    loc_port = parse_location(loc)
    if port is None:
        port = loc_port
    if port is None:
        raise PortError("no port number for %s" % instance_id)
    if loc_port is not None and loc_port != port:
        raise PortError("port %d disagrees with the location %r" % (port, loc))
    return PortTarget(instance_id, hub_id, paths[0], port, loc)


def cycle_instance(instance_id: str, expect: Optional[Tuple[int, int]] = None,
                   win: Any = None) -> Tuple[int, str]:
    """Reset the port ``instance_id`` sits on: (CYCLED | REFUSED | FAILED, detail)."""
    try:
        win = win or Win()
        target = resolve(instance_id, win)
        h = win.open_hub(target.hub_path)
    except PortError as exc:
        return REFUSED, str(exc)
    try:
        state = win.port_state(h, target.port)
        if state is None:
            return REFUSED, "the hub would not report port %d" % target.port
        try:
            check_port(state, expect)
        except PortError as exc:
            return REFUSED, str(exc)
        ok, err = win.cycle(h, target.port)
        if ok:
            return CYCLED, "port %d of %s" % (target.port, target.hub_instance_id)
        if err == _ERROR_ACCESS_DENIED:
            return FAILED, "access denied: resetting a USB port needs an administrator"
        return FAILED, "IOCTL_USB_HUB_CYCLE_PORT failed (error %d)" % err
    finally:
        win.close(h)
