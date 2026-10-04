"""The KB16's one administrator prompt per flash.

Two things in a KB16 flash need an administrator: installing the USB driver for
its flashing mode (once per PC), and, after every write, resetting the pad's USB
port so the bootloader starts the new firmware (usbport.py says why). One
prompt covers both.

* Driver missing: the prompt that installs it starts this helper, the flasher
  itself run elevated as

      --kb16-helper <folder> --parent <pid> [--vendor-dir <folder>]

  It runs the driver installer, reports, and waits. After the write the
  flasher (not elevated) asks it to reset the port the bootloader sits on. It
  does so only when the hub reports the expected 1EAF:0003 on that port, never
  on a port holding a DOIO pad in normal mode (usbport.cycle_instance), then
  exits. The write stays with the flasher: the helper never runs dfu-util.
* Driver already in place: nothing needs an administrator before the write, so
  the one prompt comes after it (kb16.finish_without_replug). Asking earlier
  would spend time the pad doesn't give: its bootloader leaves flashing mode on
  its own unless a download has begun. After a download it waits for the reset
  as long as it takes.

Declined, failed, or the pad not back in time: the flasher asks for the unplug
and replug, as it did before any of this.

The flasher and the helper talk through files in a folder the flasher makes (a
program started through the administrator prompt can't be handed pipes):

    driver.json   helper -> flasher   {"status": "ran", "code": <installer exit code>}
                                       or {"status": "missing"}
    go.json       flasher -> helper   {"cycle": "<instance id>"} or {"cycle": null}

Each file is written whole under another name, then renamed into place. The
helper leaves without touching any port when told to, when the flasher exits,
when the folder goes away, or after LIFETIME_S.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from typing import Any, Callable, Optional, Tuple

from . import bundle, devices, kb16, usbport

DRIVER_FILE = "driver.json"
GO_FILE = "go.json"

POLL_S = 0.1
LIFETIME_S = 15 * 60.0          # the helper stops waiting for the write after this
DRIVER_WAIT_S = kb16.INSTALL_TIMEOUT_MS / 1000.0 + 30.0
CYCLE_WAIT_S = 30.0             # the reset itself takes well under a second
STOP_WAIT_S = 3.0

# Exit codes of the helper, beside usbport's CYCLED (0), REFUSED (3), FAILED (4).
USAGE = 2
STOPPED = 5                     # told to stop, or the flasher went away: no reset
GAVE_UP = 6                     # nobody asked within LIFETIME_S: no reset

KB16_BOOT_PREFIX = "USB\\VID_1EAF&PID_0003\\"

Clock = Callable[[], float]
Sleep = Callable[[float], None]


def write_json(path: str, value: dict) -> None:
    """Write ``value`` whole under another name, then rename it into place."""
    part = path + ".part"
    with open(part, "w", encoding="utf-8") as fh:
        json.dump(value, fh)
    os.replace(part, path)


def read_json(path: str) -> Optional[dict]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            value = json.load(fh)
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def is_kb16_bootloader(instance_id: Any) -> bool:
    """A device instance id of the KB16's bootloader (1EAF:0003), nothing else."""
    return (isinstance(instance_id, str) and len(instance_id) < 256
            and instance_id.upper().startswith(KB16_BOOT_PREFIX))


# -- the flasher's side ---------------------------------------------------------------

def helper_command(folder: str, parent_pid: int,
                   vendor_dir: Optional[str] = None) -> Tuple[str, str, str]:
    args = ["--kb16-helper", os.path.abspath(folder), "--parent", str(int(parent_pid))]
    if vendor_dir:
        args += ["--vendor-dir", os.path.abspath(vendor_dir)]
    return kb16.self_command(args)


class Helper:
    """The running helper, seen from the flasher."""

    def __init__(self, folder: str, proc: Any, clock: Clock = time.monotonic,
                 sleep: Sleep = time.sleep) -> None:
        self.folder = folder
        self.proc = proc
        self._clock = clock
        self._sleep = sleep

    def _path(self, name: str) -> str:
        return os.path.join(self.folder, name)

    def alive(self) -> bool:
        return self.proc.poll() is None

    def wait_driver(self, timeout: float = DRIVER_WAIT_S) -> Optional[dict]:
        """The installer's result, once the helper reports it (None: it didn't)."""
        deadline = self._clock() + timeout
        while True:
            record = read_json(self._path(DRIVER_FILE))
            if record is not None:
                return record
            if not self.alive() or self._clock() >= deadline:
                return read_json(self._path(DRIVER_FILE))
            self._sleep(POLL_S)

    def _wait_exit(self, timeout: float) -> Optional[int]:
        deadline = self._clock() + timeout
        while True:
            code = self.proc.poll()
            if code is not None:
                return code
            if self._clock() >= deadline:
                return None
            self._sleep(POLL_S)

    def cycle(self, instance_id: str, timeout: float = CYCLE_WAIT_S) -> str:
        """Ask the helper to reset the port ``instance_id`` sits on: FINISH_SENT
        when it did, else FINISH_FAILED (the replug is still needed)."""
        if not self.alive():
            return kb16.FINISH_FAILED
        try:
            write_json(self._path(GO_FILE), {"cycle": instance_id})
        except OSError:
            return kb16.FINISH_FAILED
        code = self._wait_exit(timeout)
        return kb16.FINISH_SENT if code == usbport.CYCLED else kb16.FINISH_FAILED

    def stop(self) -> None:
        """Tell a waiting helper to leave without a reset; tidy up either way."""
        try:
            if self.alive():
                try:
                    write_json(self._path(GO_FILE), {"cycle": None})
                except OSError:
                    pass
                else:
                    self._wait_exit(STOP_WAIT_S)
        finally:
            self.proc.close()
            shutil.rmtree(self.folder, ignore_errors=True)


def _make_folder() -> str:
    return tempfile.mkdtemp(prefix="tunlpadflash-")


def install_driver(vendor_dir: Optional[str] = None, dfu: Optional[str] = None,
                   runner: kb16.Runner = kb16.run,
                   start: Callable[[str, str, str], Tuple[str, Any]] = kb16.elevate_start,
                   command: Callable[..., Tuple[str, str, str]] = helper_command,
                   locate_installer: Callable[[Optional[str]], Optional[str]] =
                   bundle.driver_installer,
                   make_folder: Callable[[], str] = _make_folder,
                   pid: Optional[int] = None, clock: Clock = time.monotonic,
                   sleep: Sleep = time.sleep) -> Tuple[kb16.DriverResult, Optional[Helper]]:
    """One administrator prompt: start the helper, which installs the driver and
    then waits to reset the port. Returns the install's result and the helper
    when it is still waiting (the caller stops it when the flow ends)."""
    missing = kb16.DriverResult(kb16.DRIVER_MISSING, False,
                                "qmk_driver_installer is missing from this flasher.")
    if not locate_installer(vendor_dir):
        return missing, None
    folder = make_folder()
    exe, params, cwd = command(folder, os.getpid() if pid is None else pid, vendor_dir)
    status, proc = start(exe, params, cwd)
    if status != kb16.ELEVATE_RAN:
        shutil.rmtree(folder, ignore_errors=True)
        if status == kb16.ELEVATE_DECLINED:
            return kb16.DriverResult(kb16.DRIVER_DECLINED, False), None
        return kb16.DriverResult(kb16.DRIVER_FAILED, False,
                                 "the installer could not start (error %s)" % proc), None
    helper: Optional[Helper] = Helper(folder, proc, clock=clock, sleep=sleep)
    record = helper.wait_driver()
    if record is not None and record.get("status") == "missing":
        helper.stop()
        return missing, None
    ready = kb16.driver_ready(dfu=dfu, runner=runner)
    code = record.get("code") if record is not None else None
    if record is None:
        result, detail = kb16.DRIVER_FAILED, ("the installer didn't report back (helper exit "
                                              "code %s)" % proc.poll())
    elif code != 0:
        result, detail = kb16.DRIVER_FAILED, "the installer exited with code %s" % code
    else:
        result, detail = kb16.DRIVER_INSTALLED, ""
    if not helper.alive():
        helper.stop()
        helper = None
    return kb16.DriverResult(result, ready, detail, helper=helper is not None), helper


# -- the helper's side (elevated) ------------------------------------------------------

def run_installer(vendor_dir: Optional[str] = None, runner: kb16.Runner = kb16.run) -> dict:
    """Bind WinUSB to 1EAF:0003 with the bundled installer and drivers.txt (this
    process is already elevated, so no prompt of its own)."""
    installer = bundle.driver_installer(vendor_dir)
    if not installer:
        return {"status": "missing"}
    drivers = os.path.abspath(bundle.drivers_txt(vendor_dir))
    code, out = runner([installer, "--all", "--force", drivers],
                       kb16.INSTALL_TIMEOUT_MS / 1000.0, cwd=os.path.dirname(drivers))
    return {"status": "ran", "code": code, "output": (out or "")[-2000:]}


def serve(folder: str, parent_pid: int, vendor_dir: Optional[str] = None,
          runner: kb16.Runner = kb16.run,
          cycle: Callable[..., Tuple[int, str]] = usbport.cycle_instance,
          watch: Callable[[int], Any] = kb16.open_process, clock: Clock = time.monotonic,
          sleep: Sleep = time.sleep, lifetime: float = LIFETIME_S) -> int:
    """``--kb16-helper``: install the driver, wait for the flasher's word, reset
    the KB16 bootloader's port only when asked. Returns the exit code."""
    if not folder or not os.path.isdir(folder):
        return USAGE
    parent = watch(parent_pid)
    if parent is None:
        return STOPPED
    driver_path = os.path.join(folder, DRIVER_FILE)
    try:
        if parent.poll() is not None:
            return STOPPED
        try:
            write_json(driver_path, run_installer(vendor_dir, runner))
        except OSError:
            return usbport.FAILED
        deadline = clock() + lifetime
        while True:
            message = read_json(os.path.join(folder, GO_FILE))
            if message is not None:
                break
            if parent.poll() is not None or not os.path.isdir(folder):
                return STOPPED
            if clock() >= deadline:
                return GAVE_UP
            sleep(POLL_S)
        target = message.get("cycle")
        if not target:
            return STOPPED
        if not is_kb16_bootloader(target):
            return usbport.REFUSED
        code, _detail = cycle(target, devices.KB16_BOOTLOADER)
        return code
    finally:
        parent.close()
        try:
            os.remove(driver_path)
        except OSError:
            pass
