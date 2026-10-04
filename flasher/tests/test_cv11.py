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


class _Recorder:
    """A written file that logs every call the copy makes on it."""

    def __init__(self, fh, log):
        self._fh, self._log = fh, log

    def write(self, data):
        self._log.append(("write", bytes(data)))
        return self._fh.write(data)

    def flush(self):
        self._log.append(("flush",))
        return self._fh.flush()

    def fileno(self):
        return self._fh.fileno()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self._log.append(("close",))
        return self._fh.__exit__(*exc)


def test_flash_writes_the_whole_image_in_one_write_call(tmp_path, monkeypatch):
    # The CV11's bootloader resets about 0.5 s after the last block it received
    # while the UF2 set is incomplete, and jumps into the half-written firmware
    # (spike/quiet_copy.py). The copy must never pause between blocks: no
    # chunked writer, no progress loop. One write call carries every byte, and
    # this image is far bigger than Python's write buffer.
    drive = _drive(tmp_path, "e", GOOD_INFO)
    data = bytes(range(256)) * 2 * 240                     # 240 UF2-sized blocks
    img = tmp_path / "tunlstack-cv11-1.0.0.uf2"
    img.write_bytes(data)
    log = []
    real_open = open

    def recording_open(path, mode="r", *args, **kwargs):
        fh = real_open(path, mode, *args, **kwargs)
        return _Recorder(fh, log) if "w" in mode else fh
    monkeypatch.setattr(cv11, "open", recording_open, raising=False)
    monkeypatch.setattr(cv11.os, "fsync", lambda fd: log.append(("fsync",)))
    res = cv11.flash(str(img), drive, api=FakeDrives([drive]))
    assert res.ok
    writes = [entry for entry in log if entry[0] == "write"]
    assert len(writes) == 1 and writes[0][1] == data
    assert [entry[0] for entry in log] == ["write", "flush", "fsync", "close"]
    assert (tmp_path / "e" / img.name).read_bytes() == data


def test_the_flasher_never_hands_the_cv11_copy_a_writer_of_its_own(monkeypatch):
    from tunlpadflash import controller
    seen = []
    monkeypatch.setattr(cv11, "flash", lambda *args, **kwargs: seen.append(kwargs)
                        or cv11.CopyResult(True))
    controller.RealPorts().cv11_flash("x.uf2", "E:\\")
    assert seen == [{}]                                     # the single-write default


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
