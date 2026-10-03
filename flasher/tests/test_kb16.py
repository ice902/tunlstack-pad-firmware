"""kb16.py: dfu-util argv + retries, the driver check, the one-prompt driver
install. dfu-util and the installer are fakes; nothing is run."""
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


class Elevate:
    def __init__(self, outcome):
        self.outcome = outcome
        self.calls = []

    def __call__(self, exe, params, cwd):
        self.calls.append((exe, params, cwd))
        return self.outcome


def test_install_driver_runs_the_installer_elevated_with_the_bundled_list(tmp_path):
    drivers = tmp_path / "drivers.txt"
    drivers.write_text("winusb,STM32duino Bootloader,1EAF,0003,x\n", encoding="utf-8")
    elevate = Elevate((kb16.ELEVATE_RAN, 0))
    res = kb16.install_driver(installer="C:\\b\\qmk_driver_installer.exe",
                              drivers_txt=str(drivers), elevate=elevate,
                              dfu="dfu.exe", runner=Runner([(0, LISTING_READY)]))
    assert res.status == kb16.DRIVER_INSTALLED and res.ready
    exe, params, cwd = elevate.calls[0]
    assert exe == "C:\\b\\qmk_driver_installer.exe"
    assert params == '--all --force "%s"' % drivers
    assert cwd == str(tmp_path)


def test_install_driver_declined():
    elevate = Elevate((kb16.ELEVATE_DECLINED, None))
    runner = Runner([])
    res = kb16.install_driver(installer="i.exe", drivers_txt="d.txt", elevate=elevate,
                              dfu="dfu.exe", runner=runner)
    assert res.status == kb16.DRIVER_DECLINED and not res.ready
    assert runner.calls == []


def test_install_driver_failed_exit_code_rechecks():
    res = kb16.install_driver(installer="i.exe", drivers_txt="d.txt",
                              elevate=Elevate((kb16.ELEVATE_RAN, 3)),
                              dfu="dfu.exe", runner=Runner([(0, LISTING_NONE)]))
    assert res.status == kb16.DRIVER_FAILED and not res.ready
    assert "3" in res.detail


def test_install_driver_installed_but_pad_left_flashing_mode():
    res = kb16.install_driver(installer="i.exe", drivers_txt="d.txt",
                              elevate=Elevate((kb16.ELEVATE_RAN, 0)),
                              dfu="dfu.exe", runner=Runner([(0, LISTING_NONE)]))
    assert res.status == kb16.DRIVER_INSTALLED and not res.ready


def test_install_driver_missing_installer():
    res = kb16.install_driver(installer=None, drivers_txt="d.txt",
                              elevate=Elevate((kb16.ELEVATE_RAN, 0)), dfu="dfu.exe",
                              runner=Runner([]), locate_installer=lambda: None)
    assert res.status == kb16.DRIVER_MISSING
