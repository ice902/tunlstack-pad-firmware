"""admindir.py: the administrators-only folder the elevated helper runs the
driver installer from. Copies are checked after they are made; a name with no
pin, or a copy that isn't the pinned file, is refused and the folder removed.
Nothing here is elevated: the folder maker is a fake, except for the live
checks of the Windows calls themselves, made in a test's own temp folder."""
import ctypes
import hashlib
import os
import re
import subprocess

import pytest

from tunlpadflash import admindir, bundle

INSTALLER, DRIVERS = b"MZ installer", b"winusb,STM32duino Bootloader,1EAF,0003,x\n"
PINS = {"qmk_driver_installer.exe": hashlib.sha256(INSTALLER).hexdigest(),
        "drivers.txt": hashlib.sha256(DRIVERS).hexdigest()}


@pytest.fixture
def sources(tmp_path):
    src = tmp_path / "unpacked"
    src.mkdir()
    (src / "qmk_driver_installer.exe").write_bytes(INSTALLER)
    (src / "drivers.txt").write_bytes(DRIVERS)
    return [(str(src / "qmk_driver_installer.exe"), "qmk_driver_installer.exe"),
            (str(src / "drivers.txt"), "drivers.txt")]


@pytest.fixture
def maker(tmp_path):
    made = []

    def make_dir():
        path = str(tmp_path / ("admin-%d" % len(made)))
        os.mkdir(path)
        made.append(path)
        return path
    make_dir.made = made
    return make_dir


def test_stage_copies_then_checks_every_copy(sources, maker):
    folder = admindir.stage(sources, pins=PINS, make_dir=maker)
    assert folder == maker.made[0]
    assert sorted(os.listdir(folder)) == ["drivers.txt", "qmk_driver_installer.exe"]
    with open(os.path.join(folder, "qmk_driver_installer.exe"), "rb") as fh:
        assert fh.read() == INSTALLER


def test_stage_refuses_a_file_that_isnt_the_pinned_one(sources, maker):
    with open(sources[0][0], "ab") as fh:
        fh.write(b"swapped")
    with pytest.raises(admindir.Refused, match="qmk_driver_installer.exe"):
        admindir.stage(sources, pins=PINS, make_dir=maker)
    assert not os.path.exists(maker.made[0])          # nothing left to run


def test_stage_refuses_a_name_without_a_pin_before_making_a_folder(sources):
    def no_folder():
        raise AssertionError("no folder for an unpinned file")
    with pytest.raises(admindir.Refused, match="no pinned"):
        admindir.stage([(sources[0][0], "dfu-util.exe")], pins=PINS, make_dir=no_folder)
    sneaky = "..\\qmk_driver_installer.exe"           # a pin, but a path, not a name
    with pytest.raises(admindir.Refused):
        admindir.stage([(sources[0][0], sneaky)], pins=dict(PINS, **{sneaky: PINS[
            "qmk_driver_installer.exe"]}), make_dir=no_folder)


def test_stage_failing_copy_removes_the_folder(sources, maker, tmp_path):
    missing = [(str(tmp_path / "gone.exe"), "qmk_driver_installer.exe")]
    with pytest.raises(OSError):
        admindir.stage(missing, pins=PINS, make_dir=maker)
    assert not os.path.exists(maker.made[0])


def test_the_real_pins_cover_what_the_helper_runs():
    assert set(bundle.PINNED) == {"qmk_driver_installer.exe", "drivers.txt"}
    for digest in bundle.PINNED.values():
        assert re.fullmatch(r"[0-9a-f]{64}", digest)


def test_make_names_a_fresh_folder_directly_under_the_parent():
    created = []
    path = admindir.make(parent="C:\\PD", create=created.append, token=lambda: "ab" * 16)
    assert path == "C:\\PD\\TUNLstack-Pad-Flasher-" + "ab" * 16
    assert created == [path]


def test_make_passes_the_failure_on():
    def create(path):
        raise OSError(1307, "This security ID may not be assigned as the owner")
    with pytest.raises(OSError):
        admindir.make(parent="C:\\PD", create=create)


def test_the_access_list_is_administrators_only():
    # owner Administrators; protected (nothing inherited from above); full
    # control for SYSTEM and Administrators only, passed to every file inside
    assert admindir.SDDL == "O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)"
    aces = re.findall(r"\(([^)]*)\)", admindir.SDDL.split("D:")[1])
    assert sorted(a.split(";")[-1] for a in aces) == ["BA", "SY"]
    assert all(a.startswith("A;OICI;FA;") for a in aces)


# -- the Windows calls, live (no elevation) -----------------------------------------

def test_program_data_is_the_known_folder_not_the_environment(monkeypatch, tmp_path):
    real = admindir.program_data()
    monkeypatch.setenv("ProgramData", str(tmp_path))
    assert admindir.program_data() == real != str(tmp_path)
    assert os.path.isdir(real)


def test_create_dir_sets_the_list_in_one_step_and_never_reuses_a_name(tmp_path):
    # The real list names Administrators as owner, which only an elevated program
    # may do; this one gives the owner (the test) full control so it can clean up.
    sddl = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW)"
    path = str(tmp_path / "made")
    admindir.create_dir(path, sddl)
    assert os.path.isdir(path)
    acl = subprocess.run(["icacls", path], capture_output=True, text=True,
                         encoding="utf-8", errors="replace").stdout
    assert "(I)" not in acl                           # nothing inherited
    assert "Users:" not in acl and "Everyone" not in acl
    with pytest.raises(OSError):
        admindir.create_dir(path, sddl)               # exists: never reused


def test_only_an_elevated_program_can_make_the_real_folder(tmp_path):
    if ctypes.WinDLL("shell32").IsUserAnAdmin():
        pytest.skip("elevated: Administrators may own the folder here")
    path = str(tmp_path / "admin-only")
    with pytest.raises(OSError):
        admindir.create_dir(path)
    assert not os.path.exists(path)
