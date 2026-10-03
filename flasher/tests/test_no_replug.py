"""The KB16's no-replug finish (opt-in): the controller step, kb16.finish_without_replug,
the hidden --cycle-port command, usbport's port checks, and the spike's target
choice. No hardware: Windows is a fake."""
import io
import os
import sys

import pytest

from fakes import FakePorts
from spike import port_cycle
from tunlpadflash import bundle, cli, kb16, usbport
from tunlpadflash import controller as C

KB16_BOOT_ID = "USB\\VID_1EAF&PID_0003\\x"


def make(tmp_path, try_no_replug=True):
    ports = FakePorts(tmp_path)
    steps = []

    def on_step(step):
        steps.append(step)
        ports.react(step)

    ctl = C.Controller(ports, on_step=on_step, confirm=lambda step: True,
                       try_no_replug=try_no_replug)
    return ports, ctl, steps


# -- controller ---------------------------------------------------------------------

def test_kb16_finish_brings_the_pad_back_with_no_replug(tmp_path):
    ports, ctl, steps = make(tmp_path)
    pad = ports.add("kb16", "tunl")
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DONE, res.step
    t = list(res.trace)
    assert t.index("write") < t.index("finish") < t.index("done")
    assert "instruct_replug" not in t and "wait_app_mode" not in t
    assert ("kb16_finish", KB16_BOOT_ID) in ports.calls
    assert pad.mode == "app" and pad.firmware == "tunl"
    finish = [s for s in steps if s.id == "finish"][0]
    assert "permission" in finish.body and "don't need to unplug" in finish.body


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


def test_without_the_option_nothing_changes(tmp_path):
    ports, ctl, _ = make(tmp_path, try_no_replug=False)
    ports.add("kb16", "tunl")
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DONE
    assert "finish" not in res.trace and "instruct_replug" in res.trace
    assert not [c for c in ports.calls if c[0] == "kb16_finish"]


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


def test_cli_help_hides_cycle_port(capsys):
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["--help"])
    text = capsys.readouterr().out
    assert "--cycle-port" not in text and "--try-no-replug" in text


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
