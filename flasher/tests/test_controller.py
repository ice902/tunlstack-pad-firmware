"""controller.py: every flow against the pretend USB world in fakes.py."""
import json
import os

import pytest
from pathlib import Path

from fakes import FakePorts, GOOD_INFO, OTHER_MTKB_INFO, make_restore_image
from tunlpadflash import controller as C
from tunlpadflash import backup, kb16, ping, restore
from tunlpadflash.devices import UsbDevice, Volume


def make(tmp_path, driver_installed=True, confirm=True):
    ports = FakePorts(tmp_path, driver_installed=driver_installed)
    steps = []

    def on_step(step):
        steps.append(step)
        ports.react(step)

    ctl = C.Controller(ports, on_step=on_step, confirm=lambda step: confirm)
    return ports, ctl, steps


def ids(result):
    return [s for s in result.trace]


# -- happy paths -----------------------------------------------------------------

def test_stock_kb16_first_flash(tmp_path):
    ports, ctl, steps = make(tmp_path, driver_installed=False)
    pad = ports.add("kb16", "stock")
    res = ctl.run(C.FLASH)
    assert res.outcome == C.DONE, res.step
    t = ids(res)
    assert t[:4] == ["detect", "confirm", "instruct_key_hold", "wait_bootloader"]
    assert t.index("ensure_driver") < t.index("backup") < t.index("identity_check") \
        < t.index("write") < t.index("finish") < t.index("done")
    assert "send_boot" not in t and "instruct_replug" not in t
    assert ("install_driver",) in ports.calls
    # ONE administrator prompt: the driver install's helper also resets the port
    assert ports.install_stays == [True] and ports.finish_via == ["helper"]
    driver = [s for s in steps if s.id == "ensure_driver"][0]
    assert "Click Yes" in driver.body and "won't need to unplug" in driver.body
    finish = [s for s in steps if s.id == "finish"][0]
    assert "permission" not in finish.body and "don't need to unplug" in finish.body
    assert ports.written() == [("kb16_flash", ports.images["kb16"].path)]
    assert pad.firmware == "tunl" and pad.app_ident == "D010:1601"
    assert ports.backups.kb16_stock_id() == "D010:1601"
    assert ports.journal.read() is None                    # cleared once verified
    assert res.step.body.startswith("Done. Your keys light up whenever TUNLstack 1.0.1 or later is running.")
    assert ports.backup_folder in res.step.body          # the backup it made: where
    key_hold = [s for s in steps if s.id == "instruct_key_hold"][0]
    assert key_hold.image == "kb16-hold" and "top-left" in key_hold.body


def test_qmk_placeholder_board_is_never_flashed(tmp_path):
    # FEED:6060 (QMK's placeholder id, also DOIO's old KB16 image) names no
    # pad: no KB16 is found, no key-hold is asked for, nothing is written.
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "stock", app_ident="FEED:6060")
    res = ctl.run(C.FLASH)
    assert res.outcome != C.DONE
    assert res.step.id == "no_pad"
    assert ports.written() == [] and ports.key_holds == 0
    assert ports.backups.kb16_stock_id() is None


def test_stock_cv11_first_flash_backs_up_current_uf2(tmp_path):
    ports, ctl, steps = make(tmp_path)
    pad = ports.add("cv11", "stock")
    original = pad.current
    res = ctl.run(C.FLASH, "cv11")
    assert res.outcome == C.DONE, res.step
    t = ids(res)
    assert "ensure_driver" not in t
    assert t.index("backup") < t.index("write")
    saved = ports.backups.newest_cv11_backup()
    assert saved and Path(saved).read_bytes() == original
    assert ports.written() == [("cv11_flash", ports.images["cv11"].path, pad.drive)]
    assert pad.app_ident == "45D4:1102"
    assert [s for s in steps if s.id == "instruct_key_hold"][0].image == "cv11-hold"


def test_ours_update_is_hands_free_and_never_backed_up(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "tunl")
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DONE
    t = ids(res)
    assert "send_boot" in t and "instruct_key_hold" not in t and "backup" not in t
    assert ports.key_holds == 0
    assert not ports.backups.has_backup("kb16")


def test_flash_on_a_stale_pad_updates_it(tmp_path):
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("cv11", "stale")
    res = ctl.run(C.FLASH)
    assert res.outcome == C.DONE
    assert "send_boot" in ids(res) and pad.firmware == "tunl"
    assert not ports.backups.has_backup("cv11")


def test_existing_backup_is_never_replaced(tmp_path):
    ports, ctl, _ = make(tmp_path)
    first = ports.backups.backup_kb16("D010:1601")
    folder = os.path.dirname(first)
    ports.add("kb16", "stock")
    res = ctl.run(C.FLASH)
    assert res.outcome == C.DONE and "backup" not in ids(res)
    assert os.listdir(folder) == [os.path.basename(first)]
    assert ports.backups.kb16_stock_id() == "D010:1601"
    assert res.step.body == "Done. Your keys light up whenever TUNLstack 1.0.1 or later is running."


def test_a_backup_in_the_old_documents_folder_counts(tmp_path):
    # Earlier builds saved to Documents: that backup is used, never a second one.
    ports, ctl, _ = make(tmp_path)
    old = backup.BackupStore(ports.legacy_backup_folder)
    old.backup_kb16("D010:1601")
    ports.add("kb16", "stock")
    res = ctl.run(C.FLASH)
    assert res.outcome == C.DONE and "backup" not in ids(res)
    assert not os.path.exists(ports.backup_folder)
    assert "saved in this folder" not in res.step.body


@pytest.mark.parametrize("pad,words", [
    ("cv11", "The firmware your CV11 came with is saved in this folder:"),
    ("kb16", "A note of which firmware your KB16 came with is saved in this folder:"),
])
def test_done_names_the_folder_a_new_backup_went_to(tmp_path, pad, words):
    ports, ctl, steps = make(tmp_path)
    ports.add(pad, "stock")
    res = ctl.run(C.FLASH)
    assert res.outcome == C.DONE, res.step
    lines = res.step.body.split("\n")
    assert lines[0] == "Done. Your keys light up whenever TUNLstack 1.0.1 or later is running."
    assert words in lines and lines[lines.index(words) + 1] == ports.backup_folder
    saving = [st for st in steps if st.id == "backup"][0]
    assert ports.backup_folder in saving.body
    confirm = [st for st in steps if st.id == "confirm"][0]
    assert "Documents" not in confirm.body and "backups folder" in confirm.body


def test_done_names_the_folder_after_a_retry_too(tmp_path):
    # The backup was made by the attempt that failed; the retry that finishes
    # the job still says where it is.
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "stock")
    ports.copy_ok = False
    assert ctl.run(C.FLASH).step.id == "write_failed"
    ports.copy_ok = True
    res = ctl.retry()
    assert res.outcome == C.DONE, res.step
    assert ports.backup_folder in res.step.body


# -- identity: wrong device means ABORT, nothing written ------------------------------

def test_rev1_bootloader_appearing_aborts(tmp_path):
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("kb16", "stock")
    pad.on_key_hold = "rev1"
    res = ctl.run(C.FLASH)
    assert res.outcome == C.ABORTED
    assert res.step.id == "identity_mismatch" and "rev1" in res.step.body
    assert ports.written() == [] and not res.written
    assert ctl.retry() is None                              # an abort is not retried


def test_other_mtkb_board_drive_while_waiting_for_kb16_aborts(tmp_path):
    ports, ctl, steps = make(tmp_path)
    pad = ports.add("kb16", "stock")
    pad.on_key_hold = "nothing"

    def on_step(step):
        steps.append(step)
        if step.id == "instruct_key_hold":
            ports.extra_vols.append(Volume("Z:\\", GOOD_INFO))
    ctl.on_step = on_step
    res = ctl.run(C.FLASH)
    assert res.outcome == C.ABORTED and ports.written() == []
    assert not ports.backups.has_backup("kb16")             # aborted before the backup


def test_kb16_bootloader_while_waiting_for_cv11_aborts(tmp_path):
    ports, ctl, steps = make(tmp_path)
    ports.add("cv11", "stock").on_key_hold = "nothing"

    def on_step(step):
        if step.id == "instruct_key_hold":
            ports.extra_usb.append(UsbDevice("USB\\VID_1EAF&PID_0003\\9", 0x1EAF, 3, 0x0201))
    ctl.on_step = on_step
    res = ctl.run(C.FLASH)
    assert res.outcome == C.ABORTED and ports.written() == []
    assert not ports.backups.has_backup("cv11")


def test_matching_drive_while_the_checked_pad_stays_plugged_in_aborts(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "stock").on_key_hold = "nothing"     # never leaves normal mode

    def on_step(step):
        if step.id == "instruct_key_hold":
            ports.extra_vols.append(Volume("Y:\\", GOOD_INFO))  # someone else's MTKB board
    ctl.on_step = on_step
    res = ctl.run(C.FLASH)
    assert res.outcome == C.ABORTED and res.step.id == "identity_mismatch"
    assert "still plugged in" in res.step.body
    assert ports.written() == []


def test_unrelated_uf2_drive_present_from_the_start_is_not_a_mismatch(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.extra_vols.append(Volume("P:\\", "Model: Raspberry Pi RP2\nBoard-ID: RPI-RP2\n"))
    ports.add("cv11", "stock")
    assert ctl.run(C.FLASH).outcome == C.DONE


def test_other_mtkb_board_in_app_mode_is_refused(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "stock", app_ident="45D4:2001")
    res = ctl.run(C.FLASH)
    assert res.outcome == C.FAILED and res.step.id == "unsupported"
    assert ports.written() == []


# -- failures with plain messages --------------------------------------------------------

def test_driver_declined_then_retry(tmp_path):
    ports, ctl, _ = make(tmp_path, driver_installed=False)
    pad = ports.add("kb16", "stock")
    ports.driver_results = [kb16.DRIVER_DECLINED]
    res = ctl.run(C.FLASH)
    assert res.outcome == C.FAILED and res.step.id == "driver_declined"
    assert res.step.body.startswith("The USB driver wasn't installed. Nothing on your pad changed.")
    assert res.step.can_retry and ports.written() == []
    assert pad.mode == "bootloader"                         # still held in flashing mode
    res2 = ctl.retry()
    assert res2.outcome == C.DONE, res2.step
    assert pad.firmware == "tunl"
    assert [c for c in ports.calls if c == ("install_driver",)] == [("install_driver",)] * 2


def test_driver_installed_but_pad_left_flashing_mode_asks_for_one_more_key_hold(tmp_path):
    ports, ctl, _ = make(tmp_path, driver_installed=False)
    pad = ports.add("kb16", "stock")
    real_install = ports.kb16_install_driver

    def install(stay=False):
        r = real_install(stay)
        pad.mode = "app"                                   # Windows asked; the pad moved on
        return kb16.DriverResult(r.status, False, helper=r.helper)
    ports.kb16_install_driver = install
    res = ctl.run(C.FLASH)
    assert res.outcome == C.DONE, res.step
    assert ids(res).count("instruct_key_hold") == 2
    assert ports.finish_via == ["helper"]                  # still one prompt in all


def test_unreachable_pad_is_never_called_stock(tmp_path):
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("cv11", "stock")
    ports.unreachable.add(pad.path)
    res = ctl.run(C.FLASH)
    assert res.step.id == "pad_busy" and res.step.can_retry
    assert not ports.backups.has_backup("cv11") and ports.written() == []


def test_newer_firmware_is_not_downgraded(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "newer")
    res = ctl.run(C.FLASH)
    assert res.step.id == "newer" and not res.step.can_retry and ports.written() == []


def test_update_on_a_stock_pad_says_use_flash(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "stock")
    assert ctl.run(C.UPDATE).step.id == "not_ours"


def test_two_kinds_without_pad_choice(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "tunl")
    ports.add("cv11", "stock")
    assert ctl.run(C.FLASH).step.id == "choose_pad"
    assert ctl.run(C.FLASH, "cv11").outcome == C.DONE


def test_no_pad(tmp_path):
    ports, ctl, _ = make(tmp_path)
    res = ctl.run(C.FLASH)
    assert res.step.id == "no_pad" and res.step.can_retry


def test_declined_confirmation_writes_nothing(tmp_path):
    ports, ctl, _ = make(tmp_path, confirm=False)
    ports.add("kb16", "stock")
    res = ctl.run(C.FLASH)
    assert res.outcome == C.DECLINED and ports.written() == []
    assert ports.key_holds == 0


def test_boot_command_unreachable_falls_back_to_key_hold(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "tunl")
    ports.boot_result = ping.BOOT_UNREACHABLE
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DONE and ports.key_holds == 1


def test_boot_sent_but_no_bootloader_falls_back_to_key_hold_once(tmp_path):
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("cv11", "tunl")
    real = ports.send_boot

    def boot_ignored(found):
        real(found)
        pad.mode = "app"                                    # it never switched
        return ping.BOOT_SENT
    ports.send_boot = boot_ignored
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DONE and ports.key_holds == 1


def test_key_hold_never_happens(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "stock").on_key_hold = "nothing"
    res = ctl.run(C.FLASH)
    assert res.step.id == "not_in_bootloader" and res.step.can_retry
    assert "Nothing on your pad changed." in res.step.body


def test_kb16_write_failure_then_retry(tmp_path):
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("kb16", "stock")
    ports.flash_ok = False
    res = ctl.run(C.FLASH)
    assert res.step.id == "write_failed" and res.written
    assert "Nothing on your pad changed" not in res.step.body
    assert ports.journal.read()["pad"] == "kb16"
    ports.flash_ok = True
    res2 = ctl.retry()
    assert res2.outcome == C.DONE, res2.step
    assert pad.firmware == "tunl"


def test_cv11_backup_failure_writes_nothing(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "stock")

    def boom(drive):
        raise backup.BackupError("disk full", backup.FULL)
    ports.backups.backup_cv11 = boom
    res = ctl.run(C.FLASH)
    assert res.step.id == "backup_failed" and ports.written() == []
    assert ports.journal.read() is None
    assert "disk is full" in res.step.body and res.step.can_retry


def test_a_blocked_backup_names_windows_ransomware_protection(tmp_path, monkeypatch):
    # rc2 sitting: Controlled folder access blocked the write (event 1123) and
    # the window blamed a full Documents folder.
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "stock")

    def blocked(path, data):
        raise PermissionError(13, "Access is denied", str(path))
    monkeypatch.setattr(backup, "_create_exclusive", blocked)
    res = ctl.run(C.FLASH)
    assert res.step.id == "backup_failed" and ports.written() == []
    body = res.step.body
    assert "ransomware protection" in body and "Controlled folder access" in body
    assert ports.backup_folder in body
    assert "full" not in body and "Documents" not in body
    assert "Nothing on your pad changed." in body and res.step.can_retry
    assert "Access is denied" in res.step.detail


def test_a_backup_that_cant_read_the_pad_says_so(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "stock")

    def unreadable(drive):
        raise backup.BackupError("couldn't read CURRENT.UF2", backup.READ)
    ports.backups.backup_cv11 = unreadable
    res = ctl.run(C.FLASH)
    assert res.step.id == "backup_failed" and ports.written() == []
    assert "couldn't read the firmware off your pad" in res.step.body
    assert "full" not in res.step.body


def test_real_ports_save_to_app_data_and_read_documents_too(monkeypatch, tmp_path):
    new, old = str(tmp_path / "local" / "backups"), str(tmp_path / "Documents" / "old")
    monkeypatch.setattr(backup, "backup_dir", lambda: new)
    monkeypatch.setattr(backup, "legacy_backup_dirs", lambda: [old])
    store = C.RealPorts().backups
    assert str(store.folder) == new and [str(f) for f in store.folders] == [new, old]
    # a caller naming the folder gets exactly that folder (tests, tools)
    named = C.RealPorts(backup_folder=str(tmp_path / "x")).backups
    assert [str(f) for f in named.folders] == [str(tmp_path / "x")]


def test_image_changed_before_write_is_refused(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "tunl")

    def on_step(step):
        ports.react(step)
        if step.id == "send_boot":
            with open(ports.images["kb16"].path, "ab") as fh:
                fh.write(b"tampered")
    ctl.on_step = on_step
    res = ctl.run(C.UPDATE)
    assert res.step.id == "image_changed" and ports.written() == []


def test_no_return_retry_waits_again_without_rewriting(tmp_path):
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("cv11", "stock")
    ports.replug_returns = False
    res = ctl.run(C.FLASH)
    assert res.step.id == "no_return" and res.written
    assert ports.journal.read() is not None
    pad.mode = "app"
    pad.app_ident = "45D4:1102"
    res2 = ctl.retry()
    assert res2.outcome == C.DONE
    assert res2.trace[0] == "verify" or "write" not in res2.trace
    assert len(ports.written()) == 1


def test_verify_failure(tmp_path):
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("kb16", "stock")
    real = pad.write_image

    def bad_write(path):
        real(path)
        pad.firmware = "stock"                              # wrote, but it isn't ours
    pad.write_image = bad_write
    res = ctl.run(C.FLASH)
    assert res.step.id == "verify_failed" and res.step.can_retry


def test_port_exception_becomes_a_plain_message(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "stock")

    def broken(hid=True):
        raise OSError("SetupDiGetClassDevsW failed")
    ports.scan = broken
    res = ctl.run(C.FLASH)
    assert res.step.id == "error" and res.step.can_retry
    assert "Nothing on your pad changed." in res.step.body
    assert "SetupDi" in res.step.detail


# -- restore -----------------------------------------------------------------------

def test_restore_kb16_puts_doio_image_back(tmp_path):
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("kb16", "tunl")
    img = make_restore_image(ports, "kb16")
    res = ctl.run(C.RESTORE)
    assert res.outcome == C.DONE, res.step
    assert ports.written() == [("kb16_flash", img.path)]
    assert pad.firmware == "stock" and "original firmware again" in res.step.body
    assert "backup" not in ids(res)


def test_restore_cv11_without_backup_writes_nothing(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "tunl")
    ports.restore_errors["cv11"] = restore.RestoreError("There's no backup ... Nothing was written to your pad.")
    res = ctl.run(C.RESTORE)
    assert res.step.id == "restore_unavailable" and not res.step.can_retry
    assert ports.written() == [] and ports.calls.count(("send_boot", "cv11")) == 0


def test_the_downloaded_kb16_image_is_deleted_after_the_restore(tmp_path):
    # rc2 sitting: %TEMP%\tunlpadflash\kb16-01_v2.bin was left behind.
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("kb16", "tunl")
    img = make_restore_image(ports, "kb16")
    checked = []
    real_sha = ports.sha256_file
    ports.sha256_file = lambda path: checked.append(os.path.exists(path)) or real_sha(path)
    res = ctl.run(C.RESTORE)
    assert res.outcome == C.DONE, res.step
    assert pad.firmware == "stock"
    assert ports.written() == [("kb16_flash", img.path)]
    assert checked == [True]                              # hash re-checked, file still there
    assert not os.path.exists(img.path)
    assert ("discard_image", img.path) in ports.calls


def test_the_downloaded_image_is_deleted_when_the_restore_stops_early(tmp_path):
    ports, ctl, _ = make(tmp_path, confirm=False)
    ports.add("kb16", "tunl")
    img = make_restore_image(ports, "kb16")
    assert ctl.run(C.RESTORE).outcome == C.DECLINED
    assert not os.path.exists(img.path) and ports.written() == []


def test_a_retried_kb16_restore_gets_the_image_again(tmp_path):
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("kb16", "tunl")
    img = make_restore_image(ports, "kb16")
    ports.flash_ok = False
    assert ctl.run(C.RESTORE).step.id == "write_failed"
    assert not os.path.exists(img.path)
    ports.flash_ok = True
    res = ctl.retry()
    assert res.outcome == C.DONE, res.step
    assert pad.firmware == "stock" and not os.path.exists(img.path)


def test_a_cv11_restore_never_deletes_the_backup(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "tunl")
    img = make_restore_image(ports, "cv11")
    assert ctl.run(C.RESTORE).outcome == C.DONE
    assert os.path.exists(img.path)


def test_real_ports_delete_only_temporary_images(tmp_path):
    work = tmp_path / "tunlpadflash"
    work.mkdir()
    (work / "kb16-01_v2.bin").write_bytes(b"doio")
    keep = tmp_path / "cv11-original-20261004-052557.uf2"
    keep.write_bytes(b"backup")
    ports = C.RealPorts()
    ports.discard_image(restore.RestoreImage("cv11", str(keep), "x", "backup"))
    assert keep.exists()
    ports.discard_image(restore.RestoreImage("kb16", str(work / "kb16-01_v2.bin"), "x", "DOIO",
                                             temporary=True))
    assert not work.exists()                              # the emptied folder goes too
    ports.discard_image(restore.RestoreImage("kb16", str(work / "kb16-01_v2.bin"), "x", "DOIO",
                                             temporary=True))   # already gone: fine


def test_restore_on_a_stock_pad_is_refused(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "stock")
    assert ctl.run(C.RESTORE).step.id == "already_stock"


def test_restore_from_file_backs_up_a_stock_pad_first(tmp_path):
    ports, ctl, steps = make(tmp_path)
    pad = ports.add("cv11", "stock")
    original = pad.current
    f = tmp_path / "vial.uf2"
    f.write_bytes(b"UF2\nsomeone's vial build")
    res = ctl.run(C.RESTORE, "cv11", image_override=str(f))
    assert res.outcome == C.DONE, res.step
    assert Path(ports.backups.newest_cv11_backup()).read_bytes() == original
    confirm = [s for s in steps if s.id == "confirm"][0]
    assert ports.sha256_file(str(f)) in confirm.detail


# -- startup ------------------------------------------------------------------------

def test_startup_lists_pads_and_actions(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "tunl")
    ports.add("cv11", "stock")
    step = ctl.startup()
    assert step.id == "ready"
    assert set(step.actions) == {("update", "kb16"), ("restore", "kb16"), ("flash", "cv11")}


def test_startup_pad_already_in_flashing_mode_with_note_offers_finish(tmp_path):
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("cv11", "stock")
    pad.mode = "bootloader"
    ports.journal.write({"pad": "cv11", "action": "flash", "app_ident": "45D4:1101",
                         "image_sha256": "x"})
    step = ctl.startup()
    assert step.id == "interrupted"
    assert step.actions == (("finish", "cv11"), ("restore", "cv11"))
    res = ctl.run(C.FINISH, "cv11")
    assert res.outcome == C.DONE, res.step
    assert ids(res)[0] == "confirm" and "backup" not in ids(res)
    assert pad.firmware == "tunl"
    assert not ports.backups.has_backup("cv11")            # a half-written pad is never "original"


def test_startup_interrupted_restore_choice(tmp_path):
    ports, ctl, _ = make(tmp_path, driver_installed=True)
    pad = ports.add("kb16", "stock")
    pad.mode = "bootloader"
    ports.journal.write({"pad": "kb16", "action": "flash", "app_ident": "D010:1601"})
    make_restore_image(ports, "kb16")
    assert ctl.startup().id == "interrupted"
    res = ctl.run(C.RESTORE, "kb16")
    assert res.outcome == C.DONE, res.step
    assert pad.firmware == "stock"


def _timed_out_cv11_flash(tmp_path):
    """rc2 sitting: a CV11 flash ran out its 180 s at "Your pad didn't come
    back", leaving the note at "written"; the pad came back later by itself."""
    ports, ctl, steps = make(tmp_path)
    pad = ports.add("cv11", "stock")
    ports.replug_returns = False
    res = ctl.run(C.FLASH)
    assert res.step.id == "no_return"
    assert ports.journal.read()["written"] is True
    from tunlpadflash import devices
    pad.mode, pad.app_ident = "app", devices.OURS["cv11"]   # replugged later
    return ports, ctl, pad


def test_a_note_whose_pad_is_back_in_normal_mode_is_forgotten_at_startup(tmp_path):
    ports, _, pad = _timed_out_cv11_flash(tmp_path)
    ctl = C.Controller(ports, on_step=ports.react)      # the flasher opened again
    assert ctl.startup().id == "ready"
    assert ports.journal.read() is None
    # A later job leaves the pad in flashing mode (MT.KEY): no "a flash didn't
    # finish" offer for the old one, which did.
    pad.mode = "bootloader"
    step = ctl.startup()
    assert step.id == "bootloader_unknown" and step.actions == ()


def test_a_timed_out_flash_never_seen_back_is_still_offered_finish(tmp_path):
    # Not seen in normal mode since: the note may be all that identifies it.
    ports, ctl, pad = _timed_out_cv11_flash(tmp_path)
    note = ports.journal.read()
    pad.mode = "bootloader"
    assert ports.journal.read() == note
    assert ctl.startup().id == "interrupted"            # still offered while it IS stuck


def test_a_flow_that_finds_the_pad_in_normal_mode_forgets_an_old_note(tmp_path):
    # The command line never runs startup: the flow's own detect forgets it.
    ports, ctl, pad = _timed_out_cv11_flash(tmp_path)
    ctl.confirm = lambda step: False
    res = ctl.run(C.UPDATE)
    assert res.outcome == C.DECLINED and len(ports.written()) == 1   # the old flash's
    assert ports.journal.read() is None
    pad.mode = "bootloader"                              # whatever happens next
    res = ctl.run(C.RESTORE, "cv11")
    assert res.step.id == "in_flashing_mode"            # never resumed from the old note


def test_a_note_for_a_pad_still_in_flashing_mode_is_kept(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "stock").mode = "bootloader"
    ports.add("kb16", "tunl")                            # another pad, working normally
    ports.journal.write({"pad": "cv11", "action": "flash", "app_ident": "45D4:1101"})
    assert ctl.startup().id == "interrupted"
    assert ports.journal.read()["pad"] == "cv11"


def test_a_note_for_another_kind_of_pad_is_kept(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "tunl")
    ports.journal.write({"pad": "kb16", "action": "flash", "app_ident": "D010:1601",
                         "written": True})
    assert ctl.startup().id == "ready"
    assert ports.journal.read()["pad"] == "kb16"
    ctl.confirm = lambda step: False
    ctl.run(C.UPDATE, "cv11")
    assert ports.journal.read()["pad"] == "kb16"


def test_startup_pad_in_flashing_mode_without_note_is_not_touched(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "stock").mode = "bootloader"
    step = ctl.startup()
    assert step.id == "bootloader_unknown" and step.actions == ()
    res = ctl.run(C.FINISH, "cv11")
    assert res.step.id == "bootloader_unknown" and ports.written() == []
    res = ctl.run(C.FLASH, "cv11")
    assert res.step.id == "in_flashing_mode" and ports.written() == []


def test_startup_no_pad_and_unreachable(tmp_path):
    ports, ctl, _ = make(tmp_path)
    assert ctl.startup().id == "no_pad"
    pad = ports.add("kb16", "tunl")
    ports.unreachable.add(pad.path)
    step = ctl.startup()
    assert step.id == "ready" and step.actions == () and "can't talk" in step.body


def test_every_failure_step_is_plain_english(tmp_path):
    # a spot check across the flows above: no raw exception text in bodies
    ports, ctl, _ = make(tmp_path)
    ports.add("kb16", "stock").on_key_hold = "nothing"
    res = ctl.run(C.FLASH)
    assert "Error" not in res.step.body and "Traceback" not in res.step.body


def test_matching_drive_already_present_before_the_pad_switches_is_refused(tmp_path):
    # Another MTKB board already sitting in the same flashing mode would be
    # indistinguishable from the CV11 once it switches.
    ports, ctl, _ = make(tmp_path)
    ports.extra_vols.append(Volume("X:\\", GOOD_INFO))
    ports.add("cv11", "stock")
    res = ctl.run(C.FLASH)
    assert res.step.id == "other_in_flashing_mode" and ports.written() == []
    assert ports.key_holds == 0 and not ports.backups.has_backup("cv11")


def test_maple_device_already_present_blocks_a_kb16_flash(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.extra_usb.append(UsbDevice("USB\\VID_1EAF&PID_0003\\7", 0x1EAF, 3, 0x0200))
    ports.add("kb16", "stock")
    res = ctl.run(C.FLASH)
    assert res.step.id == "other_in_flashing_mode" and ports.written() == []


def test_two_matching_drives_appearing_abort(tmp_path):
    ports, ctl, _ = make(tmp_path)
    ports.add("cv11", "stock")

    def on_step(step):
        ports.react(step)
        if step.id == "instruct_key_hold":
            ports.extra_vols.append(Volume("W:\\", GOOD_INFO))
    ctl.on_step = on_step
    res = ctl.run(C.FLASH)
    assert res.outcome == C.ABORTED and ports.written() == []


def test_a_fresh_run_never_resumes_onto_a_flashing_mode_device(tmp_path):
    # After a KB16 was seen and flashed, a Maple device in flashing mode is NOT
    # assumed to be that KB16 on a new run: it could be another board.
    ports, ctl, _ = make(tmp_path)
    pad = ports.add("kb16", "stock")
    assert ctl.run(C.FLASH).outcome == C.DONE
    pad.mode = "bootloader"
    before = len(ports.written())
    res = ctl.run(C.FLASH)
    assert res.step.id == "in_flashing_mode"
    assert len(ports.written()) == before
