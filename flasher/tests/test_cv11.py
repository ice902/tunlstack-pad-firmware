"""cv11.py: find the CV11's UF2 drive, copy the firmware, eject. Fake drives are
temp folders; no real drive is touched."""
import os
import shutil

from tunlpadflash import cv11
from tunlpadflash.devices import Volume

GOOD_INFO = "UF2 Bootloader v2.1.1-dirty\nModel: MT KB\nBoard-ID: STM32F103-blue-pill-v0\n"
OTHER_MTKB = "UF2 Bootloader v2.1.1\nModel: MT KB\nBoard-ID: STM32F401-blackpill-v0\n"


class FakeDrives:
    def __init__(self, roots):
        self.roots = list(roots)
        self.ejected = []

    def removable_roots(self):
        return list(self.roots)

    def eject(self, root):
        self.ejected.append(root)
        return True


def _drive(tmp_path, name, info=None, current=None):
    d = tmp_path / name
    d.mkdir()
    if info is not None:
        (d / "INFO_UF2.TXT").write_text(info, encoding="utf-8")
    if current is not None:
        (d / "CURRENT.UF2").write_bytes(current)
    return str(d) + os.sep


def test_list_uf2_volumes_only_drives_with_info(tmp_path):
    e = _drive(tmp_path, "e", GOOD_INFO)
    f = _drive(tmp_path, "f", OTHER_MTKB)
    g = _drive(tmp_path, "g")                      # an ordinary USB stick
    vols = cv11.list_uf2_volumes(api=FakeDrives([e, f, g]))
    assert vols == [Volume(e, GOOD_INFO), Volume(f, OTHER_MTKB)]


def test_find_uf2_volume_good(tmp_path):
    f = _drive(tmp_path, "f", OTHER_MTKB)
    e = _drive(tmp_path, "e", GOOD_INFO)
    assert cv11.find_uf2_volume(api=FakeDrives([f, e])) == e


def test_find_uf2_volume_other_mtkb_or_garbled_is_none(tmp_path):
    f = _drive(tmp_path, "f", OTHER_MTKB)
    g = tmp_path / "g"
    g.mkdir()
    (g / "INFO_UF2.TXT").write_bytes(b"\xff\xfe\x00garbage\x00Model")
    assert cv11.find_uf2_volume(api=FakeDrives([f, str(g) + os.sep])) is None


def test_read_info_caps_size(tmp_path):
    e = _drive(tmp_path, "e", GOOD_INFO + "x" * 100000)
    assert len(cv11.read_info(e)) <= cv11.INFO_MAX_BYTES


def test_flash_copies_then_ejects(tmp_path):
    drive = _drive(tmp_path, "e", GOOD_INFO)
    img = tmp_path / "tunlstack-cv11-1.0.0.uf2"
    img.write_bytes(b"UF2\n" * 1000)
    api = FakeDrives([drive])
    res = cv11.flash(str(img), drive, api=api)
    assert res.ok and not res.uncertain
    assert (tmp_path / "e" / "tunlstack-cv11-1.0.0.uf2").read_bytes() == img.read_bytes()
    assert api.ejected == [drive]


def test_flash_error_with_drive_still_there_is_a_failure(tmp_path):
    drive = _drive(tmp_path, "e", GOOD_INFO)
    img = tmp_path / "x.uf2"
    img.write_bytes(b"data")

    def writer(dst, data):
        raise OSError(28, "No space left on device")

    res = cv11.flash(str(img), drive, api=FakeDrives([drive]), writer=writer)
    assert not res.ok
    assert "No space" in res.error


def test_flash_error_as_the_drive_vanishes_goes_on_to_verify(tmp_path):
    # The CV11 restarts the moment the last block lands, so the copy can report an
    # error as its drive disappears. The PING after the replug is the real check.
    drive = _drive(tmp_path, "e", GOOD_INFO)
    img = tmp_path / "x.uf2"
    img.write_bytes(b"data")

    def writer(dst, data):
        shutil.rmtree(drive)
        raise OSError(21, "The device is not ready")

    api = FakeDrives([drive])
    res = cv11.flash(str(img), drive, api=api, writer=writer)
    assert res.ok and res.uncertain
    assert api.ejected == []


def test_eject_failure_is_ignored(tmp_path):
    drive = _drive(tmp_path, "e", GOOD_INFO)
    img = tmp_path / "x.uf2"
    img.write_bytes(b"data")

    class Boom(FakeDrives):
        def eject(self, root):
            raise OSError("eject failed")

    assert cv11.flash(str(img), drive, api=Boom([drive])).ok
