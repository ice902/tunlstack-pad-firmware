"""Which pads are attached, in which mode, and which devices are refused.

Two modes per pad:

app         the pad running its firmware, seen as a raw HID interface
            (usage page 0xFF60, usage 0x61) on one of ``CANDIDATES``.
bootloader  the pad in flashing mode.
            KB16: USB device 1EAF:0003 (the Maple/STM32duino bootloader),
                  bcdDevice 0x0201.
            CV11: a removable drive (label MT.KEY) whose INFO_UF2.TXT says
                  "Model: MT KB" and "Board-ID: STM32F103-blue-pill-v0".

Safety rules, applied here and nowhere else:

* A flashing-mode device is only accepted as a pad when a pad of that kind was
  seen in app mode earlier in this session (``seen``). Other boards use the
  same bootloaders (the CV11's UF2 drive is shared by its maker's other
  boards), and writing a CV11 image to one of them can leave it unusable.
* The KB16 rev1 bootloader (03EB:2FF4) is refused: different chip.
* Other DOIO devices (the wireless KB16B-02 among them) and other boards from
  the CV11's maker are refused, never guessed at.
* Anything else is ignored.

``classify`` is pure: it takes a ``Snapshot`` (what Windows reports) and returns
``Found`` / ``Refused`` lists. ``scan`` builds a Snapshot from the live system.
"""
from __future__ import annotations

import ctypes
import re
from ctypes import wintypes as wt
from dataclasses import dataclass
from typing import Any, Iterable, List, Optional, Sequence, Tuple

APP = "app"
BOOTLOADER = "bootloader"

RAW_USAGE_PAGE = 0xFF60
RAW_USAGE = 0x61

#: App-mode identities: (pad, vendor id, product id, usage page, usage).
#: The same four the TUNLstack lighting engine probes; tests pin this literal.
#:
#: Never FEED:6060. DOIO's older KB16 firmware uses it, but it is QMK's
#: placeholder id: countless hobby boards carry it, and DOIO's older images for
#: its other boards (KB01-X, KB04, KB09, KB12, KB30, KB38, KB88) report the same
#: id and the same USB strings ("qmkbuilder" / "DOIO"). Nothing tells a KB16
#: apart, so a board on that id is ignored rather than flashed as a KB16.
CANDIDATES: Tuple[Tuple[str, int, int, int, int], ...] = (
    ("kb16", 0xD010, 0x1601, 0xFF60, 0x61),   # DOIO KB16 rev2: stock VIA and ours
    ("cv11", 0x45D4, 0x1102, 0xFF60, 0x61),   # YMDK CV11: ours, and community Vial
    ("cv11", 0x45D4, 0x1101, 0xFF60, 0x61),   # YMDK CV11: stock
    ("cv11", 0x4D5D, 0x1101, 0xFF60, 0x61),   # YMDK CV11: stock, other vendor id
)
_CANDIDATE_IDS = {(vid, pid) for _pad, vid, pid, _up, _u in CANDIDATES}

#: The app-mode identity TUNLstack's firmware uses on each pad.
OURS = {"kb16": "D010:1601", "cv11": "45D4:1102"}

KB16_BOOTLOADER = (0x1EAF, 0x0003)
KB16_BOOTLOADER_BCD = 0x0201
KB16_REV1_BOOTLOADER = (0x03EB, 0x2FF4)
CV11_UF2_MODEL = "MT KB"
CV11_UF2_BOARD_ID = "STM32F103-blue-pill-v0"
CV11_BOOTLOADER_IDENT = "UF2 MT KB"

DOIO_VID = 0xD010
MTKB_VIDS = (0x45D4, 0x4D5D)

R_KB16_REV1 = ("This looks like a DOIO KB16 rev1 in flashing mode. It has a different "
               "chip, and only the KB16 rev2 is supported. Nothing will be written to it.")
R_MAPLE_OTHER = ("A device in flashing mode that uses the same kind of bootloader as the "
                 "KB16, but it isn't a KB16 rev2. Nothing will be written to it.")
R_KB16_UNANCHORED = ("A device in KB16-style flashing mode. The flasher didn't see a KB16 "
                     "in normal mode first, so it can't be sure which board this is.")
R_CV11_UNANCHORED = ("A drive in CV11-style flashing mode (MT.KEY). The flasher didn't see "
                     "a CV11 in normal mode first. Other boards share this flashing mode, so "
                     "it can't be sure which board this is.")
R_UF2_OTHER = "A flashing-mode drive (UF2) that isn't a CV11. Nothing will be written to it."
R_DOIO_OTHER = ("A DOIO device that isn't the KB16 rev2 (for example the wireless "
                "KB16B-02). It isn't supported.")
R_MTKB_OTHER = ("A board from the CV11's maker that isn't a CV11. It isn't supported: "
                "flashing CV11 firmware onto it could leave it unusable.")


@dataclass(frozen=True)
class UsbDevice:
    instance_id: str
    vid: int
    pid: int
    rev: Optional[int]
    service: str = ""            # the bound driver service ("WinUSB", "HidUsb", "")


@dataclass(frozen=True)
class Volume:
    root: str                    # "E:\\"
    info: Optional[str]          # INFO_UF2.TXT text; None when the drive has none


@dataclass(frozen=True)
class Snapshot:
    hid: Tuple[dict, ...] = ()
    usb: Tuple[UsbDevice, ...] = ()
    volumes: Tuple[Volume, ...] = ()


@dataclass(frozen=True)
class Found:
    pad: str                     # "kb16" | "cv11"
    mode: str                    # APP | BOOTLOADER
    ident: str                   # "D010:1601", "1EAF:0003", "UF2 MT KB"
    path_or_drive: Any           # HID path (bytes), USB instance id, or "E:\\"
    service: str = ""            # KB16 bootloader only: its driver service


@dataclass(frozen=True)
class Refused:
    ident: str
    mode: str
    reason: str
    pad: Optional[str] = None    # set when the device looks like one of our pads


@dataclass(frozen=True)
class Detection:
    found: Tuple[Found, ...] = ()
    refused: Tuple[Refused, ...] = ()

    def app(self, pad: Optional[str] = None) -> List[Found]:
        return [f for f in self.found if f.mode == APP and (pad is None or f.pad == pad)]

    def bootloaders(self, pad: Optional[str] = None) -> List[Found]:
        return [f for f in self.found
                if f.mode == BOOTLOADER and (pad is None or f.pad == pad)]

    def refused_bootloaders(self) -> List[Refused]:
        return [r for r in self.refused if r.mode == BOOTLOADER]


def ident(vid: int, pid: int) -> str:
    return "%04X:%04X" % (vid, pid)


def parse_ident(text: str) -> Tuple[int, int]:
    vid, pid = text.split(":")
    return int(vid, 16), int(pid, 16)


_HWID_RE = re.compile(r"^USB\\VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})(?:&REV_([0-9A-Fa-f]{4}))?",
                      re.I)


def parse_hardware_id(hwid: str) -> Optional[Tuple[int, int, Optional[int]]]:
    m = _HWID_RE.match(hwid or "")
    if not m:
        return None
    rev = int(m.group(3), 16) if m.group(3) else None
    return int(m.group(1), 16), int(m.group(2), 16), rev


def usb_device_from_ids(instance_id: str, hardware_ids: Sequence[str],
                        service: str = "") -> Optional[UsbDevice]:
    """A UsbDevice for a USB device node; None for an interface child (&MI_)."""
    if "&MI_" in (instance_id or "").upper():
        return None
    best = None
    for hwid in hardware_ids:
        parsed = parse_hardware_id(hwid)
        if parsed is None:
            continue
        if best is None or (best[2] is None and parsed[2] is not None):
            best = parsed
    if best is None:
        parsed = parse_hardware_id(instance_id)
        if parsed is None:
            return None
        best = parsed
    vid, pid, rev = best
    return UsbDevice(instance_id=instance_id, vid=vid, pid=pid, rev=rev,
                     service=service or "")


def parse_uf2_info(text: Optional[str]) -> dict:
    out = {}
    for line in (text or "").splitlines():
        key, sep, value = line.partition(":")
        if sep:
            out[key.strip()] = value.strip()
    return out


def uf2_info_matches(text: Optional[str]) -> bool:
    """True only for the CV11's bootloader: Model "MT KB" and the blue-pill board id."""
    info = parse_uf2_info(text)
    return (info.get("Model") == CV11_UF2_MODEL
            and info.get("Board-ID") == CV11_UF2_BOARD_ID)


def classify(snapshot: Snapshot, seen: Iterable[str] = ()) -> Detection:
    """Found and Refused devices in ``snapshot``. ``seen`` = pad kinds seen in
    app mode earlier this session; it anchors flashing-mode devices."""
    seen = set(seen or ())
    found: List[Found] = []
    refused: List[Refused] = []
    refused_ids = set()

    def refuse(r: Refused) -> None:
        if r.ident not in refused_ids:
            refused_ids.add(r.ident)
            refused.append(r)

    # app mode: raw HID interfaces
    for info in snapshot.hid:
        vid = int(info.get("vendor_id") or 0)
        pid = int(info.get("product_id") or 0)
        page = info.get("usage_page")
        usage = info.get("usage")
        match = [c for c in CANDIDATES if c[1:] == (vid, pid, page, usage)]
        if match:
            found.append(Found(pad=match[0][0], mode=APP, ident=ident(vid, pid),
                               path_or_drive=info.get("path")))
        elif (vid, pid) in _CANDIDATE_IDS:
            continue                      # another interface of a candidate pad
        elif vid == DOIO_VID:
            refuse(Refused(ident(vid, pid), APP, R_DOIO_OTHER))
        elif vid in MTKB_VIDS:
            refuse(Refused(ident(vid, pid), APP, R_MTKB_OTHER))

    # flashing mode: USB device nodes
    for dev in snapshot.usb:
        pair = (dev.vid, dev.pid)
        if pair == KB16_BOOTLOADER:
            if dev.rev != KB16_BOOTLOADER_BCD:
                refuse(Refused(ident(*pair), BOOTLOADER, R_MAPLE_OTHER))
            elif "kb16" in seen:
                found.append(Found(pad="kb16", mode=BOOTLOADER, ident=ident(*pair),
                                   path_or_drive=dev.instance_id, service=dev.service))
            else:
                refuse(Refused(ident(*pair), BOOTLOADER, R_KB16_UNANCHORED, pad="kb16"))
        elif pair == KB16_REV1_BOOTLOADER:
            refuse(Refused(ident(*pair), BOOTLOADER, R_KB16_REV1))

    # flashing mode: UF2 drives
    for vol in snapshot.volumes:
        if vol.info is None:
            continue
        if not uf2_info_matches(vol.info):
            refuse(Refused("UF2 drive %s" % vol.root, BOOTLOADER, R_UF2_OTHER))
        elif "cv11" in seen:
            found.append(Found(pad="cv11", mode=BOOTLOADER, ident=CV11_BOOTLOADER_IDENT,
                               path_or_drive=vol.root))
        else:
            refuse(Refused("%s on %s" % (CV11_BOOTLOADER_IDENT, vol.root), BOOTLOADER,
                           R_CV11_UNANCHORED, pad="cv11"))

    return Detection(found=tuple(found), refused=tuple(refused))


def app_present(snapshot: Snapshot, app_ident: str) -> bool:
    """Is any device with this app-mode VID:PID attached (USB node or HID)?"""
    vid, pid = parse_ident(app_ident)
    if any(d.vid == vid and d.pid == pid for d in snapshot.usb):
        return True
    return any(int(i.get("vendor_id") or 0) == vid and int(i.get("product_id") or 0) == pid
               for i in snapshot.hid)


# -- live scan ------------------------------------------------------------------

_DIGCF_PRESENT = 0x02
_DIGCF_ALLCLASSES = 0x04
_SPDRP_HARDWAREID = 0x01
_SPDRP_SERVICE = 0x04
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_PROP_BUF = 4096


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


class _SP_DEVINFO_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("ClassGuid", _GUID),
                ("DevInst", wt.DWORD), ("Reserved", ctypes.c_void_p)]


class _SetupApi:
    """The SetupAPI calls the USB scan needs, on a private WinDLL instance."""

    def __init__(self) -> None:
        self.dll = ctypes.WinDLL("setupapi", use_last_error=True)
        VP, D, B = ctypes.c_void_p, wt.DWORD, wt.BOOL
        PDI = ctypes.POINTER(_SP_DEVINFO_DATA)
        LPDW = ctypes.POINTER(wt.DWORD)
        self._decl("SetupDiGetClassDevsW", VP, [VP, wt.LPCWSTR, wt.HWND, D])
        self._decl("SetupDiEnumDeviceInfo", B, [VP, D, PDI])
        self._decl("SetupDiGetDeviceInstanceIdW", B, [VP, PDI, wt.LPWSTR, D, LPDW])
        self._decl("SetupDiGetDeviceRegistryPropertyW", B, [VP, PDI, D, LPDW, VP, D, LPDW])
        self._decl("SetupDiDestroyDeviceInfoList", B, [VP])

    def _decl(self, name: str, restype: Any, argtypes: list) -> None:
        fn = getattr(self.dll, name)
        fn.restype = restype
        fn.argtypes = argtypes

    def _instance_id(self, devs: int, info: _SP_DEVINFO_DATA) -> str:
        buf = ctypes.create_unicode_buffer(1024)
        if not self.dll.SetupDiGetDeviceInstanceIdW(devs, ctypes.byref(info), buf, 1024, None):
            return ""
        return buf.value

    def _prop(self, devs: int, info: _SP_DEVINFO_DATA, prop: int) -> List[str]:
        buf = ctypes.create_string_buffer(_PROP_BUF)
        kind = wt.DWORD(0)
        needed = wt.DWORD(0)
        if not self.dll.SetupDiGetDeviceRegistryPropertyW(
                devs, ctypes.byref(info), prop, ctypes.byref(kind), buf, _PROP_BUF,
                ctypes.byref(needed)):
            return []
        size = min(needed.value or _PROP_BUF, _PROP_BUF)
        text = buf.raw[:size].decode("utf-16-le", errors="replace")
        return [s for s in text.split("\x00") if s]

    def usb_nodes(self) -> List[Tuple[str, List[str], str]]:
        """(instance id, hardware ids, service) for every present USB device node."""
        devs = self.dll.SetupDiGetClassDevsW(None, "USB", None,
                                             _DIGCF_PRESENT | _DIGCF_ALLCLASSES)
        if devs in (None, _INVALID_HANDLE):
            raise ctypes.WinError(ctypes.get_last_error())
        out = []
        try:
            idx = 0
            while True:
                info = _SP_DEVINFO_DATA()
                info.cbSize = ctypes.sizeof(info)
                if not self.dll.SetupDiEnumDeviceInfo(devs, idx, ctypes.byref(info)):
                    break
                idx += 1
                service = self._prop(devs, info, _SPDRP_SERVICE)
                out.append((self._instance_id(devs, info),
                            self._prop(devs, info, _SPDRP_HARDWAREID),
                            service[0] if service else ""))
        finally:
            self.dll.SetupDiDestroyDeviceInfoList(devs)
        return out


_setupapi: Optional[_SetupApi] = None


def usb_devices(api: Any = None) -> List[UsbDevice]:
    """Every present USB device node (interface children skipped)."""
    global _setupapi
    if api is None:
        if _setupapi is None:
            _setupapi = _SetupApi()
        api = _setupapi
    out = []
    for instance_id, hwids, service in api.usb_nodes():
        dev = usb_device_from_ids(instance_id, hwids, service)
        if dev is not None:
            out.append(dev)
    return out


def scan(hid: bool = True, hid_module: Any = None) -> Snapshot:
    """What is attached right now. ``hid=False`` skips the HID walk (it opens
    every HID interface to read its attributes; the USB and drive walks are
    cheap enough to poll several times a second)."""
    from . import cv11
    infos: Tuple[dict, ...] = ()
    if hid:
        if hid_module is None:
            from . import winhid as hid_module
        infos = tuple(hid_module.enumerate())
    return Snapshot(hid=infos, usb=tuple(usb_devices()),
                    volumes=tuple(cv11.list_uf2_volumes()))
