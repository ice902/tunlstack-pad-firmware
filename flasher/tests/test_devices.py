"""devices.py: which pads are attached, in which mode, and what is refused."""
import pytest

from tunlpadflash import devices
from tunlpadflash.devices import Snapshot, UsbDevice, Volume

GOOD_INFO = ("UF2 Bootloader v2.1.1-dirty\r\n"
             "Model: MT KB\r\n"
             "Board-ID: STM32F103-blue-pill-v0\r\n")


def hid(vid, pid, page=0xFF60, usage=0x61, path=None):
    return {"vendor_id": vid, "product_id": pid, "usage_page": page, "usage": usage,
            "path": path or ("hid#%04x_%04x_%04x" % (vid, pid, page)).encode()}


def usb(vid, pid, rev=None, service="", iid=None):
    return UsbDevice(instance_id=iid or "USB\\VID_%04X&PID_%04X\\1" % (vid, pid),
                     vid=vid, pid=pid, rev=rev, service=service)


# -- the app-mode identities ---------------------------------------------------

def test_candidates_pinned_to_literal():
    # The same four identities the TUNLstack engine probes, copied (never
    # imported). A change here must be a deliberate change in both places.
    assert devices.CANDIDATES == (
        ("kb16", 0xD010, 0x1601, 0xFF60, 0x61),
        ("cv11", 0x45D4, 0x1102, 0xFF60, 0x61),
        ("cv11", 0x45D4, 0x1101, 0xFF60, 0x61),
        ("cv11", 0x4D5D, 0x1101, 0xFF60, 0x61),
    )


def test_qmk_placeholder_id_is_no_candidate_and_anchors_nothing():
    # FEED:6060 is QMK's placeholder id. DOIO's old KB16 image used it, but so
    # do countless hobby boards and DOIO's other old images, with the same
    # USB strings ("qmkbuilder" / "DOIO"), so nothing tells a KB16 apart.
    # Seen in normal mode it must never let a KB16-style bootloader through:
    # that would put KB16 firmware on whatever board it really is.
    assert all(vid != 0xFEED for _pad, vid, _pid, _up, _u in devices.CANDIDATES)
    snap = Snapshot(hid=(hid(0xFEED, 0x6060), hid(0xFEED, 0x6060, 1, 6)),
                    usb=(usb(0x1EAF, 0x0003, 0x0201),))
    det = devices.classify(snap)
    assert det.found == () and det.app() == []
    assert [(r.ident, r.mode, r.pad) for r in det.refused] == [
        ("1EAF:0003", "bootloader", "kb16")]
    assert det.refused[0].reason == devices.R_KB16_UNANCHORED


@pytest.mark.parametrize("vid,pid,pad", [
    (0xD010, 0x1601, "kb16"),
    (0x45D4, 0x1102, "cv11"), (0x45D4, 0x1101, "cv11"), (0x4D5D, 0x1101, "cv11"),
])
def test_app_mode_candidates_found(vid, pid, pad):
    det = devices.classify(Snapshot(hid=(hid(vid, pid),)))
    assert len(det.found) == 1
    f = det.found[0]
    assert (f.pad, f.mode, f.ident) == (pad, "app", "%04X:%04X" % (vid, pid))
    assert f.path_or_drive == hid(vid, pid)["path"]
    assert det.refused == ()


def test_other_interfaces_of_a_candidate_are_ignored_not_refused():
    snap = Snapshot(hid=(hid(0xD010, 0x1601, page=0x01, usage=0x06),
                         hid(0xD010, 0x1601, page=0x0C, usage=0x01),
                         hid(0xD010, 0x1601)))
    det = devices.classify(snap)
    assert [f.ident for f in det.found] == ["D010:1601"]
    assert det.refused == ()


def test_unrelated_devices_ignored():
    det = devices.classify(Snapshot(hid=(hid(0x046D, 0xC52B), hid(0x045E, 0x0800, 1, 6))))
    assert det.found == () and det.refused == ()


def test_other_doio_device_refused_eg_wireless_kb16b():
    det = devices.classify(Snapshot(hid=(hid(0xD010, 0x1602), hid(0xD010, 0x1602, 1, 6))))
    assert det.found == ()
    assert len(det.refused) == 1                       # one entry per device, not per interface
    assert det.refused[0].ident == "D010:1602"
    assert "KB16B-02" in det.refused[0].reason


def test_other_mtkb_board_refused():
    det = devices.classify(Snapshot(hid=(hid(0x45D4, 0x2001),)))
    assert det.found == ()
    assert det.refused[0].ident == "45D4:2001"


# -- the KB16 bootloader ----------------------------------------------------------

def test_kb16_bootloader_needs_a_kb16_seen_first():
    snap = Snapshot(usb=(usb(0x1EAF, 0x0003, 0x0201),))
    det = devices.classify(snap)
    assert det.found == ()
    assert det.refused[0].ident == "1EAF:0003"
    assert det.refused[0].mode == "bootloader"
    assert det.refused[0].pad == "kb16"                # recognisable, just not anchored

    det = devices.classify(snap, seen={"kb16"})
    f = det.found[0]
    assert (f.pad, f.mode, f.ident) == ("kb16", "bootloader", "1EAF:0003")


def test_kb16_bootloader_seen_cv11_is_not_enough():
    det = devices.classify(Snapshot(usb=(usb(0x1EAF, 0x0003, 0x0201),)), seen={"cv11"})
    assert det.found == ()


def test_kb16_bootloader_wrong_bcd_refused():
    det = devices.classify(Snapshot(usb=(usb(0x1EAF, 0x0003, 0x0200),)), seen={"kb16"})
    assert det.found == ()
    assert det.refused[0].pad is None
    assert "isn't a KB16 rev2" in det.refused[0].reason


def test_kb16_rev1_bootloader_refused():
    det = devices.classify(Snapshot(usb=(usb(0x03EB, 0x2FF4, 0x0000),)), seen={"kb16"})
    assert det.found == ()
    assert det.refused[0].ident == "03EB:2FF4"
    assert "rev1" in det.refused[0].reason


def test_kb16_bootloader_carries_its_driver_service():
    det = devices.classify(Snapshot(usb=(usb(0x1EAF, 0x0003, 0x0201, "WinUSB"),)),
                           seen={"kb16"})
    assert det.found[0].service == "WinUSB"


def test_parse_hardware_id():
    assert devices.parse_hardware_id("USB\\VID_1EAF&PID_0003&REV_0201") == (0x1EAF, 3, 0x0201)
    assert devices.parse_hardware_id("USB\\VID_1eaf&PID_0003") == (0x1EAF, 3, None)
    assert devices.parse_hardware_id("HID\\VID_1EAF&PID_0003") is None
    assert devices.parse_hardware_id("USB\\ROOT_HUB30") is None


def test_usb_device_from_ids_skips_interface_children():
    d = devices.usb_device_from_ids("USB\\VID_1EAF&PID_0003\\6&1", (
        "USB\\VID_1EAF&PID_0003&REV_0201", "USB\\VID_1EAF&PID_0003"), "WinUSB")
    assert (d.vid, d.pid, d.rev, d.service) == (0x1EAF, 3, 0x0201, "WinUSB")
    assert devices.usb_device_from_ids("USB\\VID_D010&PID_1601&MI_02\\7&1", (
        "USB\\VID_D010&PID_1601&REV_0002&MI_02",), "HidUsb") is None


# -- the CV11 UF2 drive -------------------------------------------------------------

def test_uf2_predicate_good():
    assert devices.uf2_info_matches(GOOD_INFO)
    assert devices.uf2_info_matches(GOOD_INFO.replace("\r\n", "\n"))


@pytest.mark.parametrize("text", [
    "UF2 Bootloader v2.1.1\nModel: MT KB\nBoard-ID: STM32F401-blackpill\n",  # other MTKB board
    "UF2 Bootloader v3.0\nModel: Raspberry Pi RP2\nBoard-ID: RPI-RP2\n",
    "Model: MT KB\n",                                                         # no Board-ID
    "\x00\xff\xfe garbage \x01\x02",                                          # garbled
    "",
    "Model: MT KB2\nBoard-ID: STM32F103-blue-pill-v0\n",                      # near miss
    "Model: MT KB\nBoard-ID: STM32F103-blue-pill-v0-x\n",
])
def test_uf2_predicate_rejects(text):
    assert not devices.uf2_info_matches(text)


def test_cv11_drive_needs_a_cv11_seen_first():
    snap = Snapshot(volumes=(Volume("E:\\", GOOD_INFO),))
    det = devices.classify(snap)
    assert det.found == ()
    assert det.refused[0].pad == "cv11" and "Other boards" in det.refused[0].reason
    det = devices.classify(snap, seen={"cv11"})
    f = det.found[0]
    assert (f.pad, f.mode, f.path_or_drive) == ("cv11", "bootloader", "E:\\")


def test_other_uf2_drive_refused_and_plain_drive_ignored():
    snap = Snapshot(volumes=(Volume("F:\\", "Model: Raspberry Pi RP2\nBoard-ID: RPI-RP2\n"),
                             Volume("G:\\", None)))
    det = devices.classify(snap, seen={"cv11"})
    assert det.found == ()
    assert [r.ident for r in det.refused] == ["UF2 drive F:\\"]


def test_app_present_by_usb_or_hid():
    snap = Snapshot(usb=(usb(0xD010, 0x1601, 0x0002),))
    assert devices.app_present(snap, "D010:1601")
    assert not devices.app_present(snap, "45D4:1102")
    assert devices.app_present(Snapshot(hid=(hid(0x45D4, 0x1102),)), "45D4:1102")


def test_detection_helpers():
    snap = Snapshot(hid=(hid(0xD010, 0x1601), hid(0x45D4, 0x1101)),
                    usb=(usb(0x1EAF, 0x0003, 0x0201),))
    det = devices.classify(snap, seen={"kb16"})
    assert [f.pad for f in det.app()] == ["kb16", "cv11"]
    assert [f.ident for f in det.bootloaders()] == ["1EAF:0003"]
    assert [f.pad for f in det.app("cv11")] == ["cv11"]
