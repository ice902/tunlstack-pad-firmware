"""cv11.py: find the CV11's UF2 drive, copy the firmware. Fake drives are
temp folders; no real drive is touched."""
import ast
import glob
import os
import re
import shutil

from tunlpadflash import cv11
from tunlpadflash.devices import Volume

GOOD_INFO = "UF2 Bootloader v2.1.1-dirty\nModel: MT KB\nBoard-ID: STM32F103-blue-pill-v0\n"
OTHER_MTKB = "UF2 Bootloader v2.1.1\nModel: MT KB\nBoard-ID: STM32F401-blackpill-v0\n"


class FakeDrives:
    def __init__(self, roots):
        self.roots = list(roots)

    def removable_roots(self):
        return list(self.roots)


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


def test_flash_copies_the_image_onto_the_drive(tmp_path):
    drive = _drive(tmp_path, "e", GOOD_INFO)
    img = tmp_path / "tunlstack-cv11-1.0.0.uf2"
    img.write_bytes(b"UF2\n" * 1000)
    res = cv11.flash(str(img), drive)
    assert res.ok and not res.uncertain
    assert (tmp_path / "e" / "tunlstack-cv11-1.0.0.uf2").read_bytes() == img.read_bytes()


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
    res = cv11.flash(str(img), drive)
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

    res = cv11.flash(str(img), drive, writer=writer)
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

    res = cv11.flash(str(img), drive, writer=writer)
    assert res.ok and res.uncertain


# --- No raw volume handle, ever --------------------------------------------
# rc4 locked, dismounted and ejected the drive after the copy through a
# GENERIC_READ|GENERIC_WRITE handle on \\.\X:. Windows' ransomware protection
# (Controlled Folder Access) treats that as a disk-sector change, blocks it
# and shows "Unauthorized changes blocked" on EVERY CV11 flash (Defender
# event 1127, the rc4 sitting, 2026-10-04). The eject is gone; these pin it.

_RAW_PREFIXES = ("\\\\.\\", "\\\\?\\", "//./", "//?/")


def test_flash_opens_only_the_image_and_the_file_on_the_drive(tmp_path, monkeypatch):
    drive = _drive(tmp_path, "e", GOOD_INFO)
    img = tmp_path / "tunlstack-cv11-1.0.0.uf2"
    img.write_bytes(b"UF2\n" * 100)
    opened = []
    real_open, real_os_open = open, os.open

    def recording_open(path, mode="r", *args, **kwargs):
        opened.append((str(path), mode))
        return real_open(path, mode, *args, **kwargs)

    def recording_os_open(path, flags, *args, **kwargs):
        opened.append((str(path), "os.open"))
        return real_os_open(path, flags, *args, **kwargs)

    def no_winapi(*args, **kwargs):
        opened.append(("<Windows drive API>", "loaded"))   # rc4 loaded it to eject
        raise AssertionError("cv11.flash must not load a Windows API")

    monkeypatch.setattr(cv11, "open", recording_open, raising=False)
    monkeypatch.setattr(cv11.os, "open", recording_os_open)
    monkeypatch.setattr(cv11, "_api", None)
    monkeypatch.setattr(cv11, "_DriveApi", no_winapi)
    assert cv11.flash(str(img), drive).ok
    assert opened == [(str(img), "rb"), (os.path.join(drive, img.name), "wb")]
    assert not any(p.startswith(_RAW_PREFIXES) for p, _ in opened)


def test_cv11_source_never_opens_a_raw_volume_or_ejects():
    with open(cv11.__file__, encoding="utf-8") as fh:
        src = fh.read()
    tree = ast.parse(src)
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    names |= {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    for banned in ("CreateFileW", "DeviceIoControl", "eject"):
        assert banned not in names, banned
    strings = [n.value for n in ast.walk(tree)
               if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    assert not any(s.startswith(_RAW_PREFIXES) or "\\\\.\\" in s for s in strings)
    for code in ("0x00090018", "0x00090020", "0x002d4804", "0x002d4808"):
        assert code not in src.lower()            # lock, dismount, removal, eject
    assert not hasattr(cv11._DriveApi, "eject")


def test_no_flasher_module_opens_a_drive_volume_or_a_physical_disk():
    # The only raw handles the flasher may open are HID device paths (winhid)
    # and the USB hub interface path (usbport, the elevated KB16 port cycle).
    # Neither is a disk, so Controlled Folder Access does not police them. A
    # drive-letter volume (\\.\X:), a PhysicalDrive or a volume lock/eject is.
    import tunlpadflash
    pkg = os.path.dirname(tunlpadflash.__file__)
    hits = []
    for path in sorted(glob.glob(os.path.join(pkg, "*.py"))):
        with open(path, encoding="utf-8") as fh:
            for no, line in enumerate(fh, 1):
                if _DISK_HANDLE.search(line):
                    hits.append("%s:%d: %s" % (os.path.basename(path), no, line.strip()))
    assert hits == []


# Source text of a volume path in any spelling (escaped, raw, %s/{}/letter),
# a physical disk, or the volume lock/dismount/eject controls by name or code.
_DISK_HANDLE = re.compile(
    r"\\{2,4}[.?]\\{1,2}(%s|\{|[A-Z]:|Volume\{)|PhysicalDrive"
    r"|FSCTL_LOCK_VOLUME|FSCTL_DISMOUNT_VOLUME|IOCTL_STORAGE_EJECT_MEDIA"
    r"|0x00090018|0x00090020|0x002D4808", re.I)


def test_the_disk_handle_pattern_catches_rc4s_eject_in_any_spelling():
    # The scan above is only a guard if it matches the shape rc4 shipped.
    for line in (r'h = self.k32.CreateFileW("\\\\.\\%s" % root.rstrip("\\"),',
                 r'open(r"\\.\E:", "rb")',
                 r'path = f"\\\\.\\{root[:2]}"',
                 r'"\\\\.\\PhysicalDrive1"',
                 r'self._ioctl(h, _FSCTL_LOCK_VOLUME)'):
        assert _DISK_HANDLE.search(line), line
    for line in (r'h = self.k32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE,',
                 r'root = "%s:\\" % chr(ord("A") + i)'):
        assert not _DISK_HANDLE.search(line), line
