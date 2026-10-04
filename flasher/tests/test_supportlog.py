"""supportlog.py: the small support log in the flasher's app-data folder, and
what the controller and the command line write to it."""
import io
import os
import sys

import pytest

from fakes import FakePorts
from tunlpadflash import __main__ as entry
from tunlpadflash import backup, cli, supportlog
from tunlpadflash import controller as C


def read(path):
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


# -- no paths, no user name -----------------------------------------------------

@pytest.mark.parametrize("text,expect", [
    ("[WinError 5] Access is denied: 'C:\\\\Users\\\\Pat\\\\Documents\\\\TUNLstack pad "
     "backups\\\\cv11.uf2'", "[WinError 5] Access is denied: '<path>'"),
    ("couldn't read E:\\CURRENT.UF2: [Errno 2] No such file",
     "couldn't read <path>: [Errno 2] No such file"),
    ("image: C:/Users/Pat/AppData/Local/Temp/tunlpadflash/kb16-01_v2.bin", "image: <path>"),
    ("\\\\nas\\share\\fw\\vial.uf2 is gone", "<path>"),
    ("cycle USB\\VID_1EAF&PID_0003\\5&2A1B&0&3", "cycle USB\\VID_1EAF&PID_0003\\5&2A1B&0&3"),
    ("https://wiki.keebmonkey.com/doiofirmware/kb16-01_v2.bin",
     "https://wiki.keebmonkey.com/doiofirmware/kb16-01_v2.bin"),
    ("PING verdict: tunl", "PING verdict: tunl"),
    ("dfu-util said:\nNo DFU capable USB device available\n",
     "dfu-util said: | No DFU capable USB device available"),
])
def test_scrub_keeps_paths_out(text, expect):
    assert supportlog.scrub(text) == expect


def test_scrub_drops_the_user_name(monkeypatch):
    monkeypatch.setenv("USERNAME", "Pat")
    assert supportlog.scrub("signed in as pat, Patience kept") == "signed in as <user>, Patience kept"


def test_describe_names_files_and_lines_never_folders():
    def inner():
        raise OSError("couldn't open C:\\Users\\Pat\\x.json")
    try:
        inner()
    except OSError as exc:
        text = supportlog.scrub(supportlog.describe(exc))
    assert text.startswith("OSError at test_supportlog.py:")
    assert text.endswith(": couldn't open <path>")
    assert "inner <- test_supportlog.py:" in text and os.sep + "tests" not in text


def test_versions_name_the_flasher_python_and_windows():
    text = supportlog.versions()
    assert text.startswith("flasher 1.0.0, Python 3.") and "Windows 10." in text
    assert "from source" in text


# -- bounded, and never in the way ----------------------------------------------

def test_the_log_stays_small(tmp_path):
    log = supportlog.Log(tmp_path / "state" / "flasher.log", max_bytes=1000)
    for i in range(200):
        log.write("step", "write %d of 200 %s" % (i, "x" * 40))
    sizes = [os.path.getsize(tmp_path / "state" / n) for n in ("flasher.log", "flasher.log.1")]
    assert all(s <= 1000 + 200 for s in sizes)
    assert sorted(os.listdir(tmp_path / "state")) == ["flasher.log", "flasher.log.1"]
    assert "write 199 of 200" in read(tmp_path / "state" / "flasher.log")


def test_a_log_that_cant_be_written_never_stops_anything(tmp_path):
    blocker = tmp_path / "state"
    blocker.write_text("a file where the folder should be", encoding="utf-8")
    supportlog.Log(blocker / "flasher.log").write("step", "detect")      # no exception


def test_tests_never_write_the_real_log():
    assert "supportlog" in supportlog.default().path
    assert not supportlog.default().path.startswith(
        os.path.join(os.environ.get("LOCALAPPDATA", "?"), backup.STATE_DIRNAME))


# -- what the flasher writes ------------------------------------------------------

def make(tmp_path):
    ports = FakePorts(tmp_path)
    ctl = C.Controller(ports, on_step=ports.react, confirm=lambda step: True)
    return ports, ctl, os.path.join(str(tmp_path), "state", supportlog.LOG_NAME)


def test_a_job_is_logged_step_by_step_without_paths(tmp_path):
    ports, ctl, path = make(tmp_path)
    ports.add("cv11", "stock")
    ctl.startup()
    assert ctl.run(C.FLASH).outcome == C.DONE
    text = read(path)
    for line in ("pad      cv11 normal 45D4:1101 stock", "step     ready", "job      flash",
                 "step     backup", "step     write 100% Written.", "step     done done",
                 "result   done done, written"):
        assert line in text, line
    assert str(tmp_path) not in text and ":\\" not in text and ":/" not in text


def test_failures_and_their_detail_are_logged(tmp_path):
    ports, ctl, path = make(tmp_path)
    ports.add("kb16", "stock")
    ports.flash_ok = False
    res = ctl.run(C.FLASH)
    assert res.step.id == "write_failed"
    text = read(path)
    assert "step     write_failed failed [No DFU capable USB device available]" in text
    assert "result   failed write_failed, written" in text
    ctl.retry()
    assert "job      retry flash kb16 from detect" in read(path)


def test_an_unexpected_error_is_logged_with_where_it_happened(tmp_path):
    ports, ctl, path = make(tmp_path)
    ports.add("kb16", "tunl")

    def broken(found):
        raise RuntimeError("an OS surprise")
    ports.probe = broken
    assert ctl.run(C.UPDATE).step.id == "error"
    text = read(path)
    assert "error    RuntimeError at test_supportlog.py:" in text
    assert "controller.py:" in text and text.count(": an OS surprise") == 1


def test_a_blocked_backup_is_logged_as_blocked(tmp_path, monkeypatch):
    ports, ctl, path = make(tmp_path)
    ports.add("cv11", "stock")

    def blocked(p, data):
        raise PermissionError(13, "Access is denied", str(p))
    monkeypatch.setattr(backup, "_create_exclusive", blocked)
    ctl.run(C.FLASH)
    text = read(path)
    assert "backup   failed (blocked)" in text and str(tmp_path) not in text


def test_forgetting_the_note_is_logged(tmp_path):
    ports, ctl, path = make(tmp_path)
    ports.add("cv11", "tunl")
    ports.journal.write({"pad": "cv11", "action": "flash", "written": True})
    ctl.startup()
    assert "note     forgot the unfinished-flash note (cv11 flash, written)" in read(path)


def test_the_command_line_logs_its_start_and_exit_code(tmp_path, monkeypatch):
    log = supportlog.Log(tmp_path / "flasher.log")
    monkeypatch.setattr(supportlog, "_default", log)
    monkeypatch.setattr(C, "RealPorts", lambda **kw: FakePorts(tmp_path))
    assert entry.run(["--list"]) == cli.EXIT_NO_PAD
    text = read(log.path)
    assert "start    flasher 1.0.0, Python" in text and "command line: --list" in text
    assert "output   inherited" in text and "exit     4" in text


def test_the_elevated_helpers_log_nothing(tmp_path, monkeypatch):
    log = supportlog.Log(tmp_path / "flasher.log")
    monkeypatch.setattr(supportlog, "_default", log)
    monkeypatch.setattr("tunlpadflash.cli.main", lambda args: 0)
    entry.run(["--cycle-port", "USB\\VID_1EAF&PID_0003\\x", "--expect", "1EAF:0003"])
    assert not os.path.exists(log.path)


def test_real_ports_log_to_the_app_data_folder_or_where_told(tmp_path):
    assert C.RealPorts().log is supportlog.default()
    ports = C.RealPorts(log_file=str(tmp_path / "x.log"))
    ports.log.write("step", "detect")
    assert "step     detect" in read(tmp_path / "x.log")
    assert supportlog.default_path().endswith(os.path.join(backup.STATE_DIRNAME, "flasher.log"))
