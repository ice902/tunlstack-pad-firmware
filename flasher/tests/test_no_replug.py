"""The KB16's no-replug finish (the default): the controller step, the one
administrator prompt per flash (adminhelper.py: driver install + port reset),
kb16.finish_without_replug, the hidden --cycle-port / --kb16-helper commands,
usbport's port checks, and the spike's target choice. No hardware: Windows and
every elevated program are fakes; nothing is elevated, flashed or reset."""
import io
import json
import os
import sys

import pytest

from fakes import FakePorts
from spike import port_cycle
from tunlpadflash import adminhelper, bundle, cli, kb16, usbport
from tunlpadflash import controller as C

KB16_BOOT_ID = "USB\\VID_1EAF&PID_0003\\x"


def make(tmp_path, port_reset=True, driver_installed=True):
    ports = FakePorts(tmp_path, driver_installed=driver_installed)
    steps = []

    def on_step(step):
        steps.append(step)
        ports.react(step)

    ctl = C.Controller(ports, on_step=on_step, confirm=lambda step: True,
                       port_reset=port_reset)
    return ports, ctl, steps


# -- controller ---------------------------------------------------------------------

def test_the_port_reset_is_the_default():
    assert C.Controller(object()).port_reset is True


def test_kb16_finish_brings_the_pad_back_with_no_replug(tmp_path):
    ports, ctl, steps = make(tmp_path)
    pad = ports.add("kb16", "tunl")
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DONE, res.step
    t = list(res.trace)
    assert t.index("write") < t.index("finish") < t.index("done")
    assert "instruct_replug" not in t and "wait_app_mode" not in t
    assert ("kb16_finish", KB16_BOOT_ID) in ports.calls
    assert ports.finish_via == ["prompt"]          # driver in place: the one prompt is now
    assert pad.mode == "app" and pad.firmware == "tunl"
    finish = [s for s in steps if s.id == "finish"][0]
    assert "permission" in finish.body and "don't need to unplug" in finish.body


def test_first_kb16_flash_on_a_pc_asks_once_for_driver_and_reset(tmp_path):
    ports, ctl, steps = make(tmp_path, driver_installed=False)
    ports.add("kb16", "stock")
    res = ctl.run(C.FLASH)
    assert res.outcome == C.DONE, res.step
    assert ports.install_stays == [True]
    assert ports.finish_via == ["helper"]          # no second prompt
    assert "instruct_replug" not in res.trace
    finish = [s for s in steps if s.id == "finish"][0]
    assert "permission" not in finish.body


def test_every_flow_releases_the_helper(tmp_path):
    ports, ctl, _ = make(tmp_path, driver_installed=False)
    ports.add("kb16", "stock")
    ports.flash_ok = False                         # the write fails after the install
    res = ctl.run(C.FLASH)
    assert res.step.id == "write_failed"
    assert ports.calls[-1] == ("kb16_release",)
    assert not ports.helper_waiting
    ports.flash_ok = True
    res = ctl.retry()
    assert res.outcome == C.DONE, res.step
    assert ports.calls[-1] == ("kb16_release",)
    assert ports.finish_via == ["prompt"]          # a new flow, a new (single) prompt


def test_kb16_driver_declined_is_still_a_plain_retry(tmp_path):
    ports, ctl, _ = make(tmp_path, driver_installed=False)
    ports.add("kb16", "stock")
    ports.driver_results = [kb16.DRIVER_DECLINED]
    res = ctl.run(C.FLASH)
    assert res.step.id == "driver_declined" and ports.written() == []
    assert not [c for c in ports.calls if c[0] == "kb16_finish"]


def test_kb16_finish_declined_falls_back_to_the_replug(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "tunl")
    ports.finish_result = kb16.FINISH_DECLINED
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DONE, res.step
    t = list(res.trace)
    assert t.index("finish") < t.index("instruct_replug") < t.index("done")


def test_kb16_finish_failed_falls_back_to_the_replug(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "tunl")
    ports.finish_result = kb16.FINISH_FAILED
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DONE
    assert "instruct_replug" in res.trace


def test_kb16_pad_that_stays_dark_after_the_reset_gets_the_replug(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "tunl")
    ports.finish_returns = False
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DONE, res.step
    t = list(res.trace)
    assert t.index("finish") < t.index("instruct_replug")
    assert ports.clock >= C.FINISH_WAIT_S


def test_kb16_finish_failed_after_the_helper_falls_back_to_the_replug(tmp_path):
    ports, ctl, _ = make(tmp_path, driver_installed=False)
    ports.add("kb16", "stock")
    ports.finish_result = kb16.FINISH_FAILED
    res = ctl.run(C.FLASH)
    assert res.outcome == C.DONE, res.step
    assert ports.finish_via == ["helper"]
    assert list(res.trace).index("finish") < list(res.trace).index("instruct_replug")


def test_without_the_port_reset_the_old_replug_path(tmp_path):
    ports, ctl, steps = make(tmp_path, port_reset=False, driver_installed=False)
    ports.add("kb16", "stock")
    res = ctl.run(C.FLASH)
    assert res.outcome == C.DONE
    assert "finish" not in res.trace and "instruct_replug" in res.trace
    assert not [c for c in ports.calls if c[0] == "kb16_finish"]
    assert ports.install_stays == [False]          # the driver's own prompt, as before
    driver = [s for s in steps if s.id == "ensure_driver"][0]
    assert "unplug" not in driver.body


def test_cv11_never_takes_the_kb16_finish(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "tunl")
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DONE
    assert "finish" not in res.trace and "instruct_replug" in res.trace


# -- kb16.finish_without_replug -------------------------------------------------------

def test_finish_without_replug_elevates_the_cycle_port_command():
    seen = []

    def elevate(exe, params, cwd):
        seen.append((exe, params, cwd))
        return kb16.ELEVATE_RAN, 0
    assert kb16.finish_without_replug(KB16_BOOT_ID, elevate=elevate) == kb16.FINISH_SENT
    exe, params, cwd = seen[0]
    assert exe == sys.executable
    assert params.split()[:3] == ["-m", "tunlpadflash", "--cycle-port"]
    assert KB16_BOOT_ID in params and params.endswith("--expect 1EAF:0003")
    assert os.path.isdir(os.path.join(cwd, "tunlpadflash"))


@pytest.mark.parametrize("status,code,want", [
    (kb16.ELEVATE_DECLINED, None, kb16.FINISH_DECLINED),
    (kb16.ELEVATE_FAILED, 1223, kb16.FINISH_FAILED),
    (kb16.ELEVATE_RAN, 3, kb16.FINISH_FAILED),
    (kb16.ELEVATE_RAN, 4, kb16.FINISH_FAILED),
])
def test_finish_without_replug_outcomes(status, code, want):
    assert kb16.finish_without_replug(KB16_BOOT_ID,
                                      elevate=lambda e, p, c: (status, code)) == want


def test_cycle_port_command_frozen_runs_the_program_itself(monkeypatch, tmp_path):
    exe = str(tmp_path / "TUNLstack-Pad-Flasher.exe")
    monkeypatch.setattr(bundle, "frozen", lambda: True)
    monkeypatch.setattr(sys, "executable", exe)
    prog, params, cwd = kb16.cycle_port_command(KB16_BOOT_ID)
    assert prog == exe and cwd == str(tmp_path)
    assert params == "--cycle-port %s --expect 1EAF:0003" % KB16_BOOT_ID


# -- the hidden --cycle-port command ------------------------------------------------

@pytest.mark.parametrize("code,exit_code", [(usbport.CYCLED, 0), (usbport.REFUSED, 3),
                                            (usbport.FAILED, 4)])
def test_cli_cycle_port_exit_codes(monkeypatch, code, exit_code):
    calls = []

    def fake_cycle(instance_id, expect):
        calls.append((instance_id, expect))
        return code, "detail"
    monkeypatch.setattr(usbport, "cycle_instance", fake_cycle)
    out = io.StringIO()
    rc = cli.main(["--cycle-port", KB16_BOOT_ID, "--expect", "1EAF:0003"], out=out)
    assert rc == exit_code
    assert calls == [(KB16_BOOT_ID, (0x1EAF, 0x0003))]
    assert "cycle-port: detail" in out.getvalue()


def test_cli_cycle_port_bad_expect_is_a_usage_error(monkeypatch):
    monkeypatch.setattr(usbport, "cycle_instance", lambda *a: pytest.fail("must not run"))
    assert cli.main(["--cycle-port", KB16_BOOT_ID, "--expect", "nonsense"],
                    out=io.StringIO()) == cli.EXIT_USAGE


def test_cli_help_hides_the_elevated_commands(capsys):
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["--help"])
    text = capsys.readouterr().out
    assert "--no-port-reset" in text
    for hidden in ("--cycle-port", "--kb16-helper", "--parent", "--try-no-replug"):
        assert hidden not in text


@pytest.fixture
def world(tmp_path, monkeypatch):
    ports = FakePorts(tmp_path)
    original = cli._print_step

    def print_and_react(out, step):
        original(out, step)
        ports.react(step)
    monkeypatch.setattr(cli, "_print_step", print_and_react)
    return ports


def _cli(ports, *argv):
    out = io.StringIO()
    return cli.main(list(argv), ports=ports, out=out, stdin=io.StringIO("")), out.getvalue()


def test_cli_kb16_finishes_with_the_port_reset_by_default(world):
    world.add("kb16", "tunl")
    code, text = _cli(world, "--update", "--yes")
    assert code == cli.EXIT_OK
    assert "Starting the new firmware" in text and "Unplug your pad" not in text
    assert world.finish_via == ["prompt"]


def test_cli_try_no_replug_is_an_alias_for_the_default(world):
    world.add("kb16", "tunl")
    code, text = _cli(world, "--update", "--yes", "--try-no-replug")
    assert code == cli.EXIT_OK and world.finish_via == ["prompt"]


def test_cli_no_port_reset_asks_for_the_replug(world):
    world.add("kb16", "tunl")
    code, text = _cli(world, "--update", "--yes", "--no-port-reset")
    assert code == cli.EXIT_OK
    assert "Unplug your pad and plug it back in" in text
    assert not [c for c in world.calls if c[0] == "kb16_finish"]


def test_cli_no_port_reset_and_try_no_replug_contradict(world):
    assert _cli(world, "--update", "--no-port-reset", "--try-no-replug")[0] == cli.EXIT_USAGE


def test_cli_kb16_helper_runs_serve(monkeypatch, tmp_path):
    calls = []

    def fake_serve(folder, parent, vendor_dir=None):
        calls.append((folder, parent, vendor_dir))
        return adminhelper.STOPPED
    monkeypatch.setattr(adminhelper, "serve", fake_serve)
    rc = cli.main(["--kb16-helper", str(tmp_path), "--parent", "4321",
                   "--vendor-dir", "V"], out=io.StringIO())
    assert rc == adminhelper.STOPPED
    assert calls == [(str(tmp_path), 4321, "V")]


def test_cli_kb16_helper_without_parent_is_a_usage_error(monkeypatch, tmp_path):
    monkeypatch.setattr(adminhelper, "serve", lambda *a, **k: pytest.fail("must not run"))
    assert cli.main(["--kb16-helper", str(tmp_path)], out=io.StringIO()) == cli.EXIT_USAGE


# -- adminhelper: the flasher's side ---------------------------------------------------

class FakeProc:
    """An elevated helper that has (or hasn't) exited; ``on_poll`` plays its part."""

    def __init__(self, on_poll=None):
        self.code = None
        self.on_poll = on_poll
        self.closed = False

    def poll(self):
        if self.on_poll is not None:
            self.on_poll(self)
        return self.code

    def close(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _start_with(proc, seen=None):
    def start(exe, params, cwd):
        if seen is not None:
            seen.append((exe, params, cwd))
        return kb16.ELEVATE_RAN, proc
    return start


def _install(tmp_path, start, ready=True, **kw):
    folder = tmp_path / "session"
    clock = Clock()
    listing = "Found DFU: [1eaf:0003] ver=0201" if ready else "dfu-util 0.11"
    res, helper = adminhelper.install_driver(
        dfu="dfu.exe", runner=lambda argv, t, cwd=None: (0, listing), start=start,
        locate_installer=lambda v: "qmk_driver_installer.exe",
        make_folder=lambda: (folder.mkdir(), str(folder))[1], pid=4321,
        clock=clock, sleep=clock.sleep, **kw)
    return res, helper, folder


def _child_reports(record):
    def on_poll(proc):
        path = os.path.join(proc.folder, adminhelper.DRIVER_FILE)
        if not os.path.exists(path):
            adminhelper.write_json(path, record)
    return on_poll


def test_helper_command_from_source_and_frozen(monkeypatch, tmp_path):
    exe, params, cwd = adminhelper.helper_command(str(tmp_path), 4321)
    assert exe == sys.executable
    assert params.split()[:3] == ["-m", "tunlpadflash", "--kb16-helper"]
    assert params.endswith("--parent 4321")
    monkeypatch.setattr(bundle, "frozen", lambda: True)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "TUNLstack-Pad-Flasher.exe"))
    _exe, params, _cwd = adminhelper.helper_command(str(tmp_path), 7, vendor_dir=str(tmp_path))
    assert params.startswith("--kb16-helper ") and "--parent 7 --vendor-dir" in params


def test_install_starts_one_elevated_helper_that_stays(tmp_path):
    proc = FakeProc()
    seen = []

    def start(exe, params, cwd):
        seen.append((exe, params, cwd))
        proc.folder = str(tmp_path / "session")
        proc.on_poll = _child_reports({"status": "ran", "code": 0})
        return kb16.ELEVATE_RAN, proc
    res, helper, folder = _install(tmp_path, start)
    assert len(seen) == 1                                   # one prompt
    assert "--kb16-helper" in seen[0][1] and str(folder) in seen[0][1]
    assert seen[0][1].endswith("--parent 4321")
    assert res.status == kb16.DRIVER_INSTALLED and res.ready and res.helper
    assert helper is not None and helper.alive() and folder.is_dir()


def test_install_declined_starts_nothing_and_tidies_up(tmp_path):
    res, helper, folder = _install(tmp_path, lambda e, p, c: (kb16.ELEVATE_DECLINED, None))
    assert res.status == kb16.DRIVER_DECLINED and not res.helper and helper is None
    assert not folder.exists()


def test_install_failed_to_start(tmp_path):
    res, helper, _ = _install(tmp_path, lambda e, p, c: (kb16.ELEVATE_FAILED, 740))
    assert res.status == kb16.DRIVER_FAILED and "740" in res.detail and helper is None


def test_install_missing_installer_never_prompts(tmp_path):
    res, helper = adminhelper.install_driver(
        locate_installer=lambda v: None, start=lambda *a: pytest.fail("no prompt"))
    assert res.status == kb16.DRIVER_MISSING and helper is None


def test_install_helper_that_dies_before_reporting(tmp_path):
    proc = FakeProc()
    proc.code = 1
    res, helper, folder = _install(tmp_path, _start_with(proc), ready=False)
    assert res.status == kb16.DRIVER_FAILED and not res.ready and helper is None
    assert proc.closed and not folder.exists()


def test_install_installer_error_is_reported_with_the_helper_kept(tmp_path):
    proc = FakeProc()

    def start(exe, params, cwd):
        proc.folder = str(tmp_path / "session")
        proc.on_poll = _child_reports({"status": "ran", "code": 3})
        return kb16.ELEVATE_RAN, proc
    res, helper, _ = _install(tmp_path, start, ready=False)
    assert res.status == kb16.DRIVER_FAILED and "3" in res.detail and not res.ready
    assert helper is not None                               # the flow's release stops it
    helper.stop()


def _helper(tmp_path, proc):
    folder = tmp_path / "session"
    folder.mkdir()
    clock = Clock()
    return adminhelper.Helper(str(folder), proc, clock=clock, sleep=clock.sleep), folder


def test_helper_cycle_sends_the_instance_id_and_reads_the_exit_code(tmp_path):
    asked = []

    def on_poll(proc):
        go = adminhelper.read_json(os.path.join(str(tmp_path / "session"), adminhelper.GO_FILE))
        if go is not None:
            asked.append(go)
            proc.code = usbport.CYCLED
    proc = FakeProc(on_poll)
    helper, _ = _helper(tmp_path, proc)
    assert helper.cycle(KB16_BOOT_ID) == kb16.FINISH_SENT
    assert asked[0] == {"cycle": KB16_BOOT_ID}


@pytest.mark.parametrize("code", [usbport.REFUSED, usbport.FAILED, adminhelper.GAVE_UP, -1])
def test_helper_cycle_anything_but_a_reset_is_a_failure(tmp_path, code):
    def on_poll(proc):
        if os.path.exists(os.path.join(str(tmp_path / "session"), adminhelper.GO_FILE)):
            proc.code = code
    helper, _ = _helper(tmp_path, FakeProc(on_poll))
    assert helper.cycle(KB16_BOOT_ID) == kb16.FINISH_FAILED


def test_helper_cycle_when_the_helper_is_gone(tmp_path):
    proc = FakeProc()
    proc.code = adminhelper.GAVE_UP
    helper, folder = _helper(tmp_path, proc)
    assert helper.cycle(KB16_BOOT_ID) == kb16.FINISH_FAILED
    assert not (folder / adminhelper.GO_FILE).exists()


def test_helper_cycle_that_never_answers_times_out(tmp_path):
    helper, _ = _helper(tmp_path, FakeProc())
    assert helper.cycle(KB16_BOOT_ID, timeout=1.0) == kb16.FINISH_FAILED


def test_helper_stop_says_so_and_tidies_up(tmp_path):
    told = []

    def on_poll(proc):
        go = adminhelper.read_json(os.path.join(str(tmp_path / "session"), adminhelper.GO_FILE))
        if go is not None:
            told.append(go)
            proc.code = adminhelper.STOPPED
    proc = FakeProc(on_poll)
    helper, folder = _helper(tmp_path, proc)
    helper.stop()
    assert told[0] == {"cycle": None}
    assert proc.closed and not folder.exists()


# -- adminhelper: the helper's side (elevated in real life; here nothing is) --------------

class Parent:
    def __init__(self, alive_for=None):
        self.polls = 0
        self.alive_for = alive_for
        self.closed = False

    def poll(self):
        self.polls += 1
        if self.alive_for is not None and self.polls > self.alive_for:
            return 0
        return None

    def close(self):
        self.closed = True


def _serve(folder, go=None, parent=None, installer=(0, "ok"), lifetime=60.0,
           vendor_dir=None):
    cycled, runs = [], []
    parent = parent or Parent()
    clock = Clock()

    def runner(argv, timeout, cwd=None):
        runs.append((argv, cwd))
        return installer

    def sleep(s):
        clock.sleep(s)
        if go is not None and not os.path.exists(os.path.join(folder, adminhelper.GO_FILE)):
            assert adminhelper.read_json(os.path.join(folder, adminhelper.DRIVER_FILE)) \
                is not None, "the driver result comes before any wait"
            adminhelper.write_json(os.path.join(folder, adminhelper.GO_FILE), go)

    def cycle(instance_id, expect):
        cycled.append((instance_id, expect))
        return usbport.CYCLED, "port 3"

    code = adminhelper.serve(folder, 4321, vendor_dir=vendor_dir, runner=runner, cycle=cycle,
                             watch=lambda pid: parent, clock=clock, sleep=sleep,
                             lifetime=lifetime)
    return code, cycled, runs, parent


@pytest.fixture
def vendor(tmp_path):
    v = tmp_path / "vendor"
    v.mkdir()
    (v / "qmk_driver_installer.exe").write_bytes(b"MZ")
    (v / "drivers.txt").write_text("winusb,STM32duino Bootloader,1EAF,0003,x\n",
                                   encoding="utf-8")
    return str(v)


def test_serve_installs_then_resets_only_the_kb16_bootloader_when_asked(tmp_path, vendor):
    folder = str(tmp_path / "s")
    os.mkdir(folder)
    code, cycled, runs, parent = _serve(folder, go={"cycle": KB16_BOOT_ID}, vendor_dir=vendor)
    assert code == usbport.CYCLED
    assert cycled == [(KB16_BOOT_ID, (0x1EAF, 0x0003))]
    argv, cwd = runs[0]
    assert argv[0].endswith("qmk_driver_installer.exe") and argv[1:3] == ["--all", "--force"]
    assert argv[3].endswith("drivers.txt") and cwd == vendor
    assert parent.closed
    assert not os.path.exists(os.path.join(folder, adminhelper.DRIVER_FILE))   # tidied


def test_serve_told_to_stop_resets_nothing(tmp_path, vendor):
    folder = str(tmp_path / "s")
    os.mkdir(folder)
    code, cycled, _, _ = _serve(folder, go={"cycle": None}, vendor_dir=vendor)
    assert code == adminhelper.STOPPED and cycled == []


@pytest.mark.parametrize("target", ["USB\\VID_D010&PID_1601\\x", "USB\\VID_1209&PID_DB42\\x",
                                    "..\\VID_1EAF&PID_0003", 42])
def test_serve_refuses_anything_but_the_kb16_bootloader(tmp_path, vendor, target):
    folder = str(tmp_path / "s")
    os.mkdir(folder)
    code, cycled, _, _ = _serve(folder, go={"cycle": target}, vendor_dir=vendor)
    assert code == usbport.REFUSED and cycled == []


def test_serve_leaves_when_the_flasher_exits(tmp_path, vendor):
    folder = str(tmp_path / "s")
    os.mkdir(folder)
    code, cycled, _, _ = _serve(folder, parent=Parent(alive_for=3), vendor_dir=vendor)
    assert code == adminhelper.STOPPED and cycled == []


def test_serve_gives_up_after_its_lifetime(tmp_path, vendor):
    folder = str(tmp_path / "s")
    os.mkdir(folder)
    code, cycled, _, _ = _serve(folder, lifetime=1.0, vendor_dir=vendor)
    assert code == adminhelper.GAVE_UP and cycled == []


def test_serve_without_a_flasher_installs_nothing(tmp_path, vendor):
    folder = str(tmp_path / "s")
    os.mkdir(folder)
    code = adminhelper.serve(folder, 4321, vendor_dir=vendor,
                             runner=lambda *a, **k: pytest.fail("no install"),
                             cycle=lambda *a: pytest.fail("no reset"), watch=lambda pid: None)
    assert code == adminhelper.STOPPED


def test_serve_bad_folder_is_a_usage_error(tmp_path):
    assert adminhelper.serve(str(tmp_path / "nope"), 1,
                             watch=lambda pid: pytest.fail("no watch")) == adminhelper.USAGE


def test_serve_reports_a_missing_installer(tmp_path):
    folder = str(tmp_path / "s")
    os.mkdir(folder)
    empty = tmp_path / "empty"
    empty.mkdir()
    reported = []

    def sleep(s):
        reported.append(adminhelper.read_json(os.path.join(folder, adminhelper.DRIVER_FILE)))
        adminhelper.write_json(os.path.join(folder, adminhelper.GO_FILE), {"cycle": None})
    code = adminhelper.serve(folder, 4321, vendor_dir=str(empty), watch=lambda pid: Parent(),
                             runner=lambda *a, **k: pytest.fail("nothing to run"),
                             sleep=sleep)
    assert code == adminhelper.STOPPED and reported == [{"status": "missing"}]


# -- RealPorts: which way the finish goes ---------------------------------------------

class FakeHelper:
    def __init__(self):
        self.cycled, self.stopped = [], 0

    def cycle(self, instance_id):
        self.cycled.append(instance_id)
        return kb16.FINISH_SENT

    def stop(self):
        self.stopped += 1


def test_real_ports_route_the_finish_through_the_waiting_helper(monkeypatch):
    helper = FakeHelper()
    monkeypatch.setattr(adminhelper, "install_driver",
                        lambda **kw: (kb16.DriverResult(kb16.DRIVER_INSTALLED, True, helper=True),
                                      helper))
    monkeypatch.setattr(kb16, "finish_without_replug",
                        lambda instance_id: pytest.fail("no second prompt"))
    ports = C.RealPorts()
    assert ports.kb16_install_driver(stay=True).helper
    assert ports.kb16_finish(KB16_BOOT_ID) == kb16.FINISH_SENT
    assert helper.cycled == [KB16_BOOT_ID]
    ports.kb16_release()
    ports.kb16_release()                                    # idempotent
    assert helper.stopped == 1


def test_real_ports_without_a_helper_prompt_once_at_the_finish(monkeypatch):
    asked = []
    monkeypatch.setattr(kb16, "finish_without_replug",
                        lambda instance_id: asked.append(instance_id) or kb16.FINISH_SENT)
    ports = C.RealPorts()
    assert ports.kb16_finish(KB16_BOOT_ID) == kb16.FINISH_SENT
    assert asked == [KB16_BOOT_ID]


def test_real_ports_old_path_installs_with_its_own_prompt(monkeypatch):
    monkeypatch.setattr(kb16, "install_driver",
                        lambda **kw: kb16.DriverResult(kb16.DRIVER_INSTALLED, True))
    monkeypatch.setattr(adminhelper, "install_driver", lambda **kw: pytest.fail("no helper"))
    assert not C.RealPorts().kb16_install_driver(stay=False).helper


# -- usbport ------------------------------------------------------------------------

def test_parse_location():
    assert usbport.parse_location("Port_#0003.Hub_#0003") == 3
    assert usbport.parse_location("Port_#0010.Hub_#0001") == 10
    assert usbport.parse_location("") is None
    assert usbport.parse_location("Hub_#0003") is None


@pytest.mark.parametrize("state,expect", [
    (usbport.PortState(0xD010, 0x1601, 1), None),               # KB16 in normal mode
    (usbport.PortState(0xD010, 0x1601, 1), (0xD010, 0x1601)),   # ...even when asked for
    (usbport.PortState(0, 0, usbport.STATUS_NONE), None),       # nothing connected
    (usbport.PortState(0x1209, 0xDB42, 1), (0x1EAF, 0x0003)),   # a different device
])
def test_check_port_refuses(state, expect):
    with pytest.raises(usbport.PortError):
        usbport.check_port(state, expect)


def test_check_port_accepts_the_expected_device_and_a_failed_enumeration():
    usbport.check_port(usbport.PortState(0x1EAF, 0x0003, 1), (0x1EAF, 0x0003))
    usbport.check_port(usbport.PortState(0, 0, 2), None)


class FakeWin:
    def __init__(self, port_state, cycle_result=(True, 0), present=True):
        self.state = port_state
        self.cycle_result = cycle_result
        self.present = present
        self.cycled = []
        self.closed = 0

    def locate(self, instance_id):
        if not self.present:
            raise usbport.PortError("not present")
        return 7

    def parent(self, devinst):
        return 1

    def device_id(self, devinst):
        return "USB\\ROOT_HUB30\\4&0&0&0"

    def hub_paths(self, hub_id):
        return ["\\\\?\\hub"]

    def address(self, devinst):
        return 10

    def location(self, devinst):
        return "Port_#0010.Hub_#0003"

    def open_hub(self, path):
        return 99

    def close(self, h):
        self.closed += 1

    def port_state(self, h, port):
        return self.state

    def cycle(self, h, port):
        self.cycled.append(port)
        return self.cycle_result


def test_cycle_instance_resets_the_expected_device():
    win = FakeWin(usbport.PortState(0x1EAF, 0x0003, 1))
    code, _ = usbport.cycle_instance(KB16_BOOT_ID, (0x1EAF, 0x0003), win)
    assert code == usbport.CYCLED and win.cycled == [10] and win.closed == 1


def test_cycle_instance_never_resets_the_kb16_in_normal_mode():
    win = FakeWin(usbport.PortState(0xD010, 0x1601, 1))
    code, detail = usbport.cycle_instance(KB16_BOOT_ID, (0x1EAF, 0x0003), win)
    assert code == usbport.REFUSED and win.cycled == [] and "DOIO" in detail


def test_cycle_instance_absent_device_is_refused():
    win = FakeWin(usbport.PortState(0x1EAF, 0x0003, 1), present=False)
    code, _ = usbport.cycle_instance(KB16_BOOT_ID, (0x1EAF, 0x0003), win)
    assert code == usbport.REFUSED and win.cycled == []


def test_cycle_instance_access_denied_says_administrator():
    win = FakeWin(usbport.PortState(0x1EAF, 0x0003, 1), cycle_result=(False, 5))
    code, detail = usbport.cycle_instance(KB16_BOOT_ID, (0x1EAF, 0x0003), win)
    assert code == usbport.FAILED and "administrator" in detail


# -- the spike's target choice ------------------------------------------------------

N = port_cycle.Node


def test_spike_kb16_never_falls_back_to_a_failed_node():
    with pytest.raises(port_cycle.ToolError):
        port_cycle.pick_target("kb16", [N("USB\\VID_0000&PID_0002\\5&1&0&3", 0, 2, 43),
                                        N("USB\\VID_D010&PID_1601\\s", 0xD010, 0x1601)])


def test_spike_cv11_prefers_its_own_identities():
    boot = N("USB\\VID_1209&PID_DB42\\s", 0x1209, 0xDB42)
    app = N("USB\\VID_45D4&PID_1102\\s", 0x45D4, 0x1102)
    failed = N("USB\\VID_0000&PID_0002\\5&1&0&3", 0, 2, 43)
    assert port_cycle.pick_target("cv11", [app, boot, failed]) == boot
    assert port_cycle.pick_target("cv11", [app, failed]) == app
    assert port_cycle.pick_target("cv11", [failed]) == failed
    with pytest.raises(port_cycle.ToolError):
        port_cycle.pick_target("cv11", [failed, N("USB\\VID_0000&PID_0002\\5&1&0&4", 0, 2, 43)])
