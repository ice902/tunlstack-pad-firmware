"""ui.py: what the window shows for each controller step. The view model is
pure, so these tests never open a window."""
import subprocess
import sys
from pathlib import Path

import pytest

from fakes import FakePorts
from tunlpadflash import __main__ as entry
from tunlpadflash import controller as C
from tunlpadflash import ui

FLASHER = Path(__file__).resolve().parents[1]
DONE_TEXT = "Done. Your keys light up whenever TUNLstack 1.0.1 or later is running."


def labels(view):
    return [b.label for b in view.buttons]


def primary(view):
    found = [b for b in view.buttons if b.primary]
    assert len(found) <= 1, view.buttons
    return found[0] if found else None


def first(step):
    return ui.Screen().show(step, running=False)


# -- the first screen ----------------------------------------------------------------

def test_one_stock_pad_offers_flash_then_retry():
    view = first(C.Step("ready", "Ready", "DOIO KB16: original firmware.", can_retry=True,
                        actions=((C.FLASH, "kb16"),)))
    assert labels(view) == ["Flash", "Retry"]
    assert primary(view).command == ui.RUN and primary(view).action == C.FLASH \
        and primary(view).pad == "kb16"
    assert view.buttons[1].command == ui.LOOK and not view.buttons[1].primary


def test_two_pads_name_the_pad_on_each_button():
    view = first(C.Step("ready", "Ready", "...", can_retry=True,
                        actions=((C.FLASH, "kb16"), (C.UPDATE, "cv11"), (C.RESTORE, "cv11"))))
    assert labels(view) == ["Flash (KB16)", "Update (CV11)", "Restore original (CV11)", "Retry"]
    assert primary(view).label == "Flash (KB16)"


def test_ours_offers_update_and_restore_original():
    view = first(C.Step("ready", "Ready", "...", can_retry=True,
                        actions=((C.UPDATE, "cv11"), (C.RESTORE, "cv11"))))
    assert labels(view) == ["Update", "Restore original", "Retry"]


def test_no_pad_is_a_retry():
    view = first(C.Step("no_pad", "No pad found", "Plug in your pad.", can_retry=True))
    assert labels(view) == ["Retry"] and primary(view).command == ui.LOOK


def test_pad_left_in_flashing_mode_offers_finish_or_restore():
    view = first(C.Step("interrupted", "Your KB16 is in flashing mode", "...",
                        actions=((C.FINISH, "kb16"), (C.RESTORE, "kb16"))))
    assert labels(view) == ["Finish", "Restore original"]
    assert primary(view).action == C.FINISH


# -- a flow running ------------------------------------------------------------------

def test_confirm_asks_start_or_cancel_and_keeps_detail_behind_details():
    view = ui.Screen().show(C.Step("confirm", "Flash your KB16", "The flasher will...",
                                   detail="image: x\nsha256: y"), running=True)
    assert labels(view) == ["Start", "Cancel"]
    assert primary(view).command == ui.START and view.buttons[1].command == ui.CANCEL
    assert view.detail == "image: x\nsha256: y" and view.body == "The flasher will..."


def test_key_hold_shows_the_picture_and_keeps_it_while_waiting():
    screen = ui.Screen()
    hold = screen.show(C.Step("instruct_key_hold", "Put your pad in flashing mode",
                              C.HOLD_BODY["kb16"], image="kb16-hold"), running=True)
    assert hold.image == "kb16-hold" and hold.buttons == ()
    wait = screen.show(C.Step("wait_bootloader", "Waiting for flashing mode",
                              "Waiting for your KB16 to switch to flashing mode."), running=True)
    assert wait.image == "kb16-hold"
    assert wait.title == "Put your pad in flashing mode" and wait.body == C.HOLD_BODY["kb16"]
    assert wait.status == "Waiting for your KB16 to switch to flashing mode."


def test_waiting_after_the_boot_command_has_no_picture():
    screen = ui.Screen()
    screen.show(C.Step("send_boot", "Switching your pad to flashing mode", "..."), running=True)
    wait = screen.show(C.Step("wait_bootloader", "Waiting for flashing mode", "Waiting."),
                       running=True)
    assert wait.image is None and wait.title == "Waiting for flashing mode"


def test_write_shows_a_moving_bar_and_guards_closing_until_written():
    screen = ui.Screen()
    v0 = screen.show(C.Step("write", "Writing the firmware", "Don't unplug the pad.",
                            progress=0.0), running=True)
    assert v0.progress == 0.0 and v0.indeterminate and v0.guard_close and v0.buttons == ()
    v1 = screen.show(C.Step("write", "Writing the firmware", "Waiting for the pad (try 2 of 20).",
                            progress=0.05), running=True)
    assert v1.body == "Don't unplug the pad." and v1.status == "Waiting for the pad (try 2 of 20)."
    assert v1.indeterminate and v1.guard_close
    v2 = screen.show(C.Step("write", "Writing the firmware", "Written.", progress=1.0),
                     running=True)
    assert v2.progress == 1.0 and not v2.indeterminate and not v2.guard_close


def test_other_steps_have_no_bar_and_no_buttons():
    view = ui.Screen().show(C.Step("instruct_replug", "Unplug your pad and plug it back in",
                                   "Unplug the pad..."), running=True)
    assert view.progress is None and view.buttons == () and not view.guard_close


# -- the end of a flow ---------------------------------------------------------------

def test_done_is_the_final_card():
    view = ui.Screen().show(C.Step("done", "Done", DONE_TEXT, outcome=C.DONE), running=True)
    assert view.final and view.body == DONE_TEXT
    assert labels(view) == ["Close", "Start over"] and primary(view).command == ui.CLOSE


def test_recoverable_failure_offers_retry():
    view = ui.Screen().show(C.Step("driver_declined", "The USB driver wasn't installed",
                                   "Nothing on your pad changed.", can_retry=True,
                                   outcome=C.FAILED, detail="code 1223"), running=True)
    assert labels(view) == ["Retry", "Close"] and primary(view).command == ui.RETRY
    assert view.detail == "code 1223" and not view.final


@pytest.mark.parametrize("outcome", [C.ABORTED, C.DECLINED, C.FAILED])
def test_final_failure_offers_start_over(outcome):
    view = ui.Screen().show(C.Step("x", "Stopped", "...", can_retry=False, outcome=outcome),
                            running=True)
    assert labels(view) == ["Start over", "Close"] and primary(view).command == ui.LOOK


def test_every_label_is_one_the_window_knows():
    known = {"Flash", "Update", "Restore original", "Finish", "Retry", "Start", "Cancel",
             "Close", "Start over"}
    view = first(C.Step("ready", "Ready", "...", can_retry=True,
                        actions=tuple((a, "kb16") for a in C.ACTIONS)))
    assert set(labels(view)) <= known


# -- the controller's real steps, start to finish -------------------------------------

def _drive(tmp_path, pad, firmware, action):
    ports = FakePorts(tmp_path)
    ports.add(pad, firmware)
    screen = ui.Screen()
    views = []

    def on_step(step):
        views.append(screen.show(step, running=True))
        ports.react(step)

    ctl = C.Controller(ports, on_step=on_step, confirm=lambda step: True)
    first_view = ui.Screen().show(ctl.startup(), running=False)
    return ctl.run(action, pad), views, first_view


@pytest.mark.parametrize("pad", ["kb16", "cv11"])
def test_stock_pad_flash_as_the_window_shows_it(tmp_path, pad):
    result, views, start = _drive(tmp_path, pad, "stock", C.FLASH)
    assert result.outcome == C.DONE
    assert labels(start)[0] == "Flash"
    hold = [v for v in views if v.step_id == "instruct_key_hold"]
    assert hold and hold[0].image == "%s-hold" % pad
    waiting = [v for v in views if v.step_id == "wait_bootloader"]
    assert waiting and all(v.image == "%s-hold" % pad for v in waiting)
    assert any(v.progress is not None for v in views)
    # only the confirm step and the last card carry buttons while a flow runs
    with_buttons = [v.step_id for v in views if v.buttons]
    assert with_buttons == ["confirm", "done"]
    assert views[-1].final and views[-1].body.startswith(DONE_TEXT)
    assert "saved in this folder:" in views[-1].body       # first flash: where the backup is


def test_ours_update_via_boot_command_shows_no_picture(tmp_path):
    result, views, start = _drive(tmp_path, "cv11", "tunl", C.UPDATE)
    assert result.outcome == C.DONE
    assert labels(start) == ["Update", "Restore original", "Retry"]
    assert all(v.image is None for v in views)


# -- pictures and start-up -----------------------------------------------------------

def test_pick_image_nearest_scale():
    every = lambda f: True
    assert ui.pick_image("kb16-hold", 1.0, every) == "kb16-hold.png"
    assert ui.pick_image("kb16-hold", 1.25, every) == "kb16-hold@1.5x.png"
    assert ui.pick_image("kb16-hold", 1.5, every) == "kb16-hold@1.5x.png"
    assert ui.pick_image("kb16-hold", 3.0, every) == "kb16-hold@2x.png"
    assert ui.pick_image("kb16-hold", 2.0, lambda f: f == "kb16-hold.png") == "kb16-hold.png"
    assert ui.pick_image("kb16-hold", 1.0, lambda f: False) is None


@pytest.mark.parametrize("name", ["kb16-hold", "cv11-hold"])
def test_pictures_exist_at_every_scale(name):
    from tunlpadflash import bundle
    for suffix, size in (("", (248, 200)), ("@1.5x", (372, 300)), ("@2x", (496, 400))):
        data = (bundle.assets_dir() / ("%s%s.png" % (name, suffix))).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        width = int.from_bytes(data[16:20], "big")
        height = int.from_bytes(data[20:24], "big")
        assert (width, height) == size


def test_the_view_model_does_not_load_tkinter():
    code = "import sys, tunlpadflash.ui; print('tkinter' in sys.modules)"
    out = subprocess.run([sys.executable, "-c", code], cwd=str(FLASHER), capture_output=True,
                         text=True, encoding="utf-8", check=True).stdout.strip()
    assert out == "False"


def test_arguments_run_the_command_line_and_none_open_the_window(monkeypatch):
    seen = []
    monkeypatch.setattr("tunlpadflash.cli.main", lambda args: seen.append(("cli", args)) or 7)
    monkeypatch.setattr("tunlpadflash.ui.main", lambda: seen.append(("ui",)) or 0)
    assert entry.run(["--list"]) == 7
    assert entry.run([]) == 0
    assert seen == [("cli", ["--list"]), ("ui",)]


# -- the administrator prompts belong to the window -----------------------------------

class _Root:
    def __init__(self, inner=0x10, broken=False):
        self.inner, self.broken = inner, broken

    def update_idletasks(self):
        if self.broken:
            raise RuntimeError("the window is gone")

    def winfo_id(self):
        return self.inner


def test_window_handle_is_the_top_level_window_around_tks_child():
    assert ui.window_handle(_Root(), ancestor=lambda h: 0x20 if h == 0x10 else None) == 0x20
    assert ui.window_handle(_Root(), ancestor=lambda h: None) == 0x10
    assert ui.window_handle(_Root(broken=True), ancestor=lambda h: 1) is None


def test_the_window_hands_its_handle_to_the_ports(monkeypatch):
    class Stub:
        pass
    win = Stub()
    win.root = _Root()
    win.ctl = Stub()
    win.ctl.ports = C.RealPorts()
    monkeypatch.setattr(ui, "window_handle", lambda root: 0x4242)
    ui.Window._own_prompts(win)
    assert win.ctl.ports.owner_window == 0x4242
    win.ctl.ports = object()                     # ports without prompts: left alone
    ui.Window._own_prompts(win)
