"""kb16.py: dfu-util argv + retries, the driver check, the administrator prompt
and the window it belongs to. dfu-util and ShellExecuteExW are fakes; nothing
is run or elevated."""
import ctypes
from pathlib import Path

from tunlpadflash import kb16

DRIVERS_TXT = Path(__file__).resolve().parents[1] / "vendor" / "drivers.txt"

LISTING_READY = (
    "dfu-util 0.11\n\n"
    "Found DFU: [1eaf:0003] ver=0201, devnum=7, cfg=1, intf=0, path=\"1-3\", alt=2, "
    "name=\"STM32duino bootloader v1.0  Upload to Flash 0x8002000\", serial=\"LLM 003\"\n")
LISTING_NONE = "dfu-util 0.11\n\n"


class Runner:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def __call__(self, argv, timeout):
        self.calls.append(list(argv))
        return self.results.pop(0) if self.results else (74, "No DFU capable USB device available\n")


def test_drivers_txt_is_exactly_the_stm32duino_line():
    raw = DRIVERS_TXT.read_bytes().replace(b"\r\n", b"\n")
    assert raw == b"winusb,STM32duino Bootloader,1EAF,0003,746915ec-99d8-4a90-a722-3c85ba31e4fe\n"


def test_flash_argv():
    assert kb16.flash_argv("dfu-util.exe", "C:\\fw\\tunlstack-kb16-1.0.0.bin") == [
        "dfu-util.exe", "-a", "2", "-d", "1EAF:0003", "-D",
        "C:\\fw\\tunlstack-kb16-1.0.0.bin", "-R"]


def test_flash_retries_until_dfu_util_succeeds():
    runner = Runner([(74, "no device"), (74, "no device"), (0, "Download done.\n")])
    sleeps, attempts = [], []
    res = kb16.flash("fw.bin", dfu="dfu.exe", runner=runner, sleep=sleeps.append,
                     on_attempt=lambda i, n: attempts.append((i, n)))
    assert res.ok and res.attempts == 3
    assert len(runner.calls) == 3
    assert all(c == kb16.flash_argv("dfu.exe", "fw.bin") for c in runner.calls)
    assert sleeps == [1.0, 1.0]
    assert attempts == [(1, 20), (2, 20), (3, 20)]


def test_flash_gives_up_after_20_tries_one_second_apart():
    runner = Runner([])
    sleeps = []
    res = kb16.flash("fw.bin", dfu="dfu.exe", runner=runner, sleep=sleeps.append)
    assert not res.ok
    assert res.attempts == 20 and len(runner.calls) == 20
    assert sleeps == [1.0] * 19
    assert "No DFU" in res.output


def test_flash_without_dfu_util_fails_without_running_anything():
    runner = Runner([])
    res = kb16.flash("fw.bin", dfu=None, runner=runner, sleep=lambda s: None,
                     locate=lambda: None)
    assert not res.ok and res.attempts == 0 and runner.calls == []
    assert "dfu-util" in res.output


def test_driver_ready_reads_the_dfu_util_listing():
    r = Runner([(0, LISTING_READY)])
    assert kb16.driver_ready(dfu="dfu.exe", runner=r)
    assert r.calls == [["dfu.exe", "-l"]]
    assert not kb16.driver_ready(dfu="dfu.exe", runner=Runner([(0, LISTING_NONE)]))
    assert not kb16.driver_ready(dfu=None, runner=Runner([]), locate=lambda: None)


class Execute:
    """ShellExecuteExW, played: records what the prompt would be asked with."""

    def __init__(self, ok=True, err=0, process=0x99):
        self.ok, self.err, self.process = ok, err, process
        self.seen = []

    def __call__(self, info):
        self.seen.append({"hwnd": info.hwnd, "verb": info.lpVerb, "file": info.lpFile,
                          "params": info.lpParameters, "dir": info.lpDirectory})
        if not self.ok:
            ctypes.set_last_error(self.err)
            return False
        info.hProcess = self.process
        return True


def test_the_administrator_prompt_belongs_to_the_owner_window():
    ex = Execute()
    assert kb16._runas("C:\\f\\x.exe", "--y", "C:\\f", owner=0x1234, execute=ex) == \
        (kb16.ELEVATE_RAN, 0x99)
    assert ex.seen == [{"hwnd": 0x1234, "verb": "runas", "file": "C:\\f\\x.exe",
                        "params": "--y", "dir": "C:\\f"}]


def test_without_an_owner_the_prompt_has_none():
    ex = Execute()
    kb16._runas("x.exe", "", "C:\\", execute=ex)
    assert ex.seen[0]["hwnd"] is None


def test_prompt_declined_or_failed():
    assert kb16._runas("x.exe", "", "C:\\", owner=1, execute=Execute(False, 1223)) == \
        (kb16.ELEVATE_DECLINED, None)
    assert kb16._runas("x.exe", "", "C:\\", owner=1, execute=Execute(False, 5)) == \
        (kb16.ELEVATE_FAILED, 5)


def test_elevate_and_elevate_start_pass_the_owner_on(monkeypatch):
    seen = []

    def runas(exe, params, cwd, owner=None):
        seen.append(owner)
        return kb16.ELEVATE_DECLINED, None
    monkeypatch.setattr(kb16, "_runas", runas)
    assert kb16.elevate("a.exe", "", "C:\\", owner=7) == (kb16.ELEVATE_DECLINED, None)
    assert kb16.elevate_start("a.exe", "", "C:\\", owner=8) == (kb16.ELEVATE_DECLINED, None)
    assert kb16.elevate("a.exe", "", "C:\\") == (kb16.ELEVATE_DECLINED, None)
    assert seen == [7, 8, None]


def test_console_window_is_a_handle_or_none():
    hwnd = kb16.console_window()
    assert hwnd is None or (isinstance(hwnd, int) and hwnd > 0)


def test_the_installer_is_never_elevated_straight_from_the_unpack_folder():
    # The driver install goes through the elevated helper (adminhelper.py), which
    # runs a checked copy from an administrators-only folder.
    assert not hasattr(kb16, "install_driver")


def test_no_test_can_reach_the_real_prompt():
    # conftest.py replaces ShellExecuteExW for every test; the default goes through it.
    import pytest
    with pytest.raises(AssertionError, match="real administrator prompt"):
        kb16._runas("x.exe", "--y", "C:\\")
