"""The flasher's step-by-step flow. No window code: front ends (the command line
now, a small window later) call ``startup`` / ``run`` / ``retry`` and render the
``Step`` objects handed to ``on_step``.

Flash / Update
    detect -> prepare -> confirm -> enter (ours: BOOT command | else: key-hold
    picture) -> wait_bootloader -> [KB16: ensure_driver] -> backup (first flash
    of a stock pad only) -> identity_check -> write -> instruct_replug ->
    wait_app_mode -> verify (PING says "tunl") -> done
    KB16 (unless ``port_reset`` is off): write -> finish (the pad's USB port is
    reset; adminhelper.py: one administrator prompt per flash, shared with the
    driver install when there is one) -> verify when the pad comes back by
    itself within FINISH_WAIT_S, else -> instruct_replug as above.
Restore
    the same path with the original image, no backup, and verify = "stock".
Finish (a pad found already in flashing mode at startup)
    resume (the unfinished-flash note identifies the pad) -> prepare -> ... -> done
    KB16 whose write had finished (the note says "written": the flasher was
    closed before the pad restarted): its bootloader waits for a USB reset and
    takes no new write, so resume -> confirm -> finish_check -> finish (one
    administrator prompt; replug when declined or the pad doesn't come back)
    -> verify -> done. Nothing is written again. Only Finish is offered for it:
    a flow that would write something else (Restore original over a written
    flash, or the reverse) stops at "finish_first" with nothing written and
    the note kept, and a retry that finds it there finishes it.
    The note is forgotten once its pad is seen working in normal mode with no
    device of its kind in flashing mode (at startup, or when a flow finds the
    pad): that flash is over, however it ended (e.g. "didn't come back", the
    pad replugged later), and the note must not anchor a later flashing-mode
    device or offer to finish a flash that isn't there.

Safety, in the order it applies:
* the pad is identified in normal mode before it is asked into flashing mode;
* the flashing-mode device must be of that pad's kind AND appear as that pad
  disappears from normal mode; anything else is an ABORT with nothing written;
* a CV11 is backed up before its first flash, or nothing is written;
* the image's SHA-256 is re-checked right before writing.

All hardware and disk access goes through ``ports`` (``RealPorts`` below; the
tests pass fakes), and all waiting through ``ports.sleep`` / ``ports.monotonic``.
Jobs, steps, results and errors go to ``ports.log`` (supportlog.py) when the
ports have one.
"""
from __future__ import annotations

import functools
import os
import tempfile
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import adminhelper, backup, bundle, cv11, devices, kb16, ping, restore, supportlog

FLASH, UPDATE, RESTORE, FINISH = "flash", "update", "restore", "finish"
ACTIONS = (FLASH, UPDATE, RESTORE, FINISH)

DONE, FAILED, ABORTED, DECLINED = "done", "failed", "aborted", "declined"

POLL_S = 0.25
BOOT_WAIT_S = 20.0          # after the BOOT command
ALREADY_WAIT_S = 10.0       # a pad that was already in flashing mode
KEY_HOLD_WAIT_S = 180.0     # the person unplugs, holds, replugs
APP_WAIT_S = 180.0          # after "unplug and plug it back in"
FINISH_WAIT_S = 15.0        # after the KB16's USB port reset, before asking for a replug
VERIFY_TRIES = 3

NAME = {"kb16": "KB16", "cv11": "CV11"}
FULL_NAME = {"kb16": "DOIO KB16", "cv11": "YMDK CV11"}
HOLD_IMAGE = {"kb16": "kb16-hold", "cv11": "cv11-hold"}
HOLD_BODY = {
    "kb16": ("1. Unplug the pad.\n"
             "2. Hold down the top-left key.\n"
             "3. Keep holding it and plug the pad back in.\n"
             "4. Keep holding until this window moves on."),
    "cv11": ("1. Unplug the pad.\n"
             "2. Press the knob down and keep it pressed.\n"
             "3. Keep pressing and plug the pad back in.\n"
             "4. Keep pressing until this window moves on."),
}
HOLD_SHORT = {"kb16": "hold the top-left key", "cv11": "press and hold the knob"}
UNCHANGED = "Nothing on your pad changed."
# Windows Security's "Controlled folder access" blocks programs it doesn't know
# from writing to protected folders; the person can let this one through.
RANSOMWARE_PROTECTION = (
    "Windows didn't let the flasher save in %s. Windows Security's ransomware protection "
    "can block programs it doesn't know. To let the flasher through, open Windows "
    "Security, then Virus & threat protection, then Manage ransomware protection, then "
    "Allow an app through Controlled folder access, and add TUNLstack Pad Flasher. Then "
    "click Retry.")


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    body: str
    can_retry: bool = False
    actions: Tuple[Tuple[str, str], ...] = ()   # (action, pad) the person can pick
    image: Optional[str] = None                  # picture for the key-hold step
    progress: Optional[float] = None             # 0..1 while writing
    outcome: Optional[str] = None                # None while running; DONE/FAILED/...
    detail: str = ""                             # technical detail, never needed to act


@dataclass(frozen=True)
class Result:
    outcome: str
    step: Step
    trace: Tuple[str, ...]
    written: bool


@dataclass(frozen=True)
class PadStatus:
    found: devices.Found
    probe: Optional[ping.Probe]


@dataclass(frozen=True)
class Survey:
    pads: Tuple[PadStatus, ...]
    detection: devices.Detection


class _Stop(Exception):
    def __init__(self, step: Step, retry_from: Optional[str] = "detect", **retry_kw: Any):
        super().__init__(step.id)
        self.step = step
        self.retry_from = retry_from
        self.retry_kw = retry_kw


@dataclass
class _Run:
    action: str
    pad: Optional[str]
    image_override: Optional[str] = None
    force_key_hold: bool = False
    app: Optional[devices.Found] = None
    probe: Optional[ping.Probe] = None
    boot: Optional[devices.Found] = None
    image: Any = None
    entry: str = ""
    boot_fallback_used: bool = False
    driver_installed: bool = False
    admin_helper: bool = False       # the driver's prompt also covers the port reset
    baseline_refused: frozenset = frozenset()
    write_started: bool = False
    resumed: bool = False
    finish_only: bool = False        # a KB16 written by an earlier run: restart it, no write
    is_retry: bool = False
    backup_saved: Optional[str] = None   # the folder this run saved a backup in
    after: Optional[devices.Found] = None
    trace: List[str] = field(default_factory=list)


def _fail(id_: str, title: str, body: str, can_retry: bool = True, detail: str = "",
          outcome: str = FAILED, retry_from: Optional[str] = "detect", **kw: Any) -> _Stop:
    return _Stop(Step(id_, title, body, can_retry=can_retry, outcome=outcome, detail=detail),
                 retry_from=retry_from if can_retry else None, **kw)


def _family(action: Optional[str]) -> str:
    """What a write puts on the pad: the original firmware, or TUNLstack's."""
    return "original" if action == RESTORE else "ours"


def _written_kb16(note: Optional[dict], pad: Optional[str]) -> bool:
    """The note says a KB16 write finished and the pad hasn't restarted since."""
    return bool(note) and pad == "kb16" and note.get("pad") == "kb16" \
        and note.get("written") is True


def _abort(id_: str, body: str, detail: str = "") -> _Stop:
    return _Stop(Step(id_, "Stopped. Nothing was written",
                      body + "\n\nNothing was written to any device.",
                      can_retry=False, outcome=ABORTED, detail=detail), retry_from=None)


class Controller:
    """One per flasher session. ``seen`` (pad kinds identified in normal mode)
    lives as long as the controller: it is what anchors a flashing-mode device.
    ``port_reset`` off: a KB16 write ends with the unplug and replug, and the
    driver install is a prompt of its own (the command line's --no-port-reset)."""

    def __init__(self, ports: Any, on_step: Optional[Callable[[Step], None]] = None,
                 confirm: Optional[Callable[[Step], bool]] = None,
                 port_reset: bool = True) -> None:
        self.ports = ports
        self.on_step = on_step or (lambda step: None)
        self.confirm = confirm or (lambda step: True)
        self.port_reset = port_reset
        self.seen: set = set()
        self._last: Dict[str, Tuple[devices.Found, ping.Probe]] = {}
        self._retry: Optional[Tuple[_Run, str]] = None
        self._last_step: Optional[Step] = None

    # -- the support log -------------------------------------------------------

    def log(self, event: str, text: Any = "") -> None:
        """One line in the support log (supportlog.py), if the ports keep one."""
        log = getattr(self.ports, "log", None)
        if log is not None:
            try:
                log.write(event, text)
            except Exception:  # noqa: BLE001 - the log never stops a flow
                pass

    def _log_step(self, step: Step) -> None:
        words = [step.id]
        if step.outcome is not None:
            words.append(step.outcome)
        if step.progress is not None:
            words.append("%d%%" % round(step.progress * 100))
        if step.id == "write":
            words.append(step.body)
        if step.detail and step.outcome is not None:
            words.append("[%s]" % step.detail)
        self.log("step", " ".join(w for w in words if w))

    # -- emitting ------------------------------------------------------------

    def _emit(self, run: Optional[_Run], step: Step) -> Step:
        if run is not None:
            run.trace.append(step.id)
        self._log_step(step)
        try:
            self.on_step(step)
        except Exception as exc:  # noqa: BLE001 - showing a step must never stop the flow
            self.log("error", "showing %s: %s" % (step.id, supportlog.describe(exc)))
        return step

    # -- survey / startup ----------------------------------------------------

    def survey(self) -> Survey:
        """Every attached pad with its PING verdict, plus what is refused."""
        det = devices.classify(self.ports.scan(hid=True), seen=self.seen)
        pads = []
        for found in det.found:
            probe = None
            if found.mode == devices.APP:
                probe = self.ports.probe(found)
                self.seen.add(found.pad)
                self._last[found.pad] = (found, probe)
            pads.append(PadStatus(found, probe))
            self.log("pad", "%s %s %s%s" % (
                found.pad, "normal" if found.mode == devices.APP else "flashing", found.ident,
                (" %s%s" % (probe.kind, "" if probe.proto is None else " 0x%02X" % probe.proto))
                if probe is not None else ""))
        for refused in det.refused:
            self.log("pad", "not used: %s %s" % (
                refused.ident, "normal" if refused.mode == devices.APP else "flashing"))
        return Survey(tuple(pads), det)

    def startup(self) -> Step:
        """What the first screen shows: pads, their state, the actions offered."""
        survey = self.survey()
        det = survey.detection
        in_boot = [r.pad for r in det.refused_bootloaders() if r.pad] + \
                  [s.found.pad for s in survey.pads if s.found.mode == devices.BOOTLOADER]
        if in_boot:
            pad = in_boot[0]
            note = self.ports.journal.read()
            if note and note.get("pad") == pad:
                if _written_kb16(note, pad):
                    # Its bootloader takes no new write until it restarts: Finish
                    # is the only way on (Restore original works once it has).
                    if note.get("action") == RESTORE:
                        body = ("The original firmware was written, but the pad hasn't "
                                "restarted yet. Click Finish to start it.")
                    else:
                        body = ("The new firmware was written, but the pad hasn't restarted "
                                "yet. Click Finish to start it. After that, you can put back "
                                "the firmware it came with by clicking Restore original.")
                    actions: Tuple[Tuple[str, str], ...] = ((FINISH, pad),)
                else:
                    body = ("It looks like a flash didn't finish. Click Finish to complete it, "
                            "or Restore original to put back the firmware it came with.")
                    actions = ((FINISH, pad), (RESTORE, pad))
                return self._emit(None, Step(
                    "interrupted", "Your %s is in flashing mode" % NAME[pad], body,
                    actions=actions))
            return self._emit(None, Step(
                "bootloader_unknown", "A pad is in flashing mode",
                "The flasher can't tell which pad this is. Unplug it, wait a few seconds, "
                "and plug it back in without holding anything. Then click Retry.",
                can_retry=True))
        apps = [s for s in survey.pads if s.found.mode == devices.APP]
        # Nothing in flashing mode: a note whose pad is back in normal mode is over.
        if not det.refused_bootloaders():
            self._forget_finished_note({s.found.pad for s in apps})
        if not apps:
            if det.refused:
                return self._emit(None, Step(
                    "unsupported", "This device isn't supported",
                    "\n\n".join(r.reason for r in det.refused), can_retry=True))
            return self._emit(None, Step(
                "no_pad", "No pad found",
                "Plug in your DOIO KB16 or YMDK CV11, then click Retry. Use a USB port on "
                "the PC itself, not a hub.", can_retry=True))
        lines, actions = [], []
        for s in apps:
            pad, kind = s.found.pad, s.probe.kind
            if kind == ping.STOCK:
                lines.append("%s: original firmware. Click Flash to put TUNLstack's firmware "
                             "on it." % FULL_NAME[pad])
                actions.append((FLASH, pad))
            elif kind in (ping.TUNL, ping.STALE):
                lines.append("%s: has TUNLstack's firmware%s." % (
                    FULL_NAME[pad], "" if kind == ping.TUNL else " (an older version)"))
                actions += [(UPDATE, pad), (RESTORE, pad)]
            elif kind == ping.NEWER:
                lines.append("%s: has a newer TUNLstack firmware than this flasher carries. "
                             "Download the latest flasher to update it." % FULL_NAME[pad])
                actions.append((RESTORE, pad))
            else:
                lines.append("%s: the flasher can't talk to it. Another program may be using "
                             "it (VIA or Vial in a browser). Close it, then click Retry."
                             % FULL_NAME[pad])
        return self._emit(None, Step("ready", "Ready", "\n".join(lines), can_retry=True,
                                     actions=tuple(actions)))

    def _forget_finished_note(self, pads_in_normal_mode: Any) -> None:
        """Called only when no device of the note's kind is in flashing mode."""
        note = self.ports.journal.read()
        if note and note.get("pad") in pads_in_normal_mode:
            self.ports.journal.clear()
            self.log("note", "forgot the unfinished-flash note (%s %s%s): the pad is back in "
                     "normal mode" % (note.get("pad"), note.get("action"),
                                      ", written" if note.get("written") else ""))

    # -- running a flow ------------------------------------------------------

    def run(self, action: str, pad: Optional[str] = None, image_override: Optional[str] = None,
            force_key_hold: bool = False) -> Result:
        if action not in ACTIONS:
            raise ValueError("unknown action %r" % (action,))
        run = _Run(action=action, pad=pad, image_override=image_override,
                   force_key_hold=force_key_hold)
        self.log("job", "%s %s%s%s" % (action, pad or "(any pad)",
                                       " from a file" if image_override else "",
                                       "" if self.port_reset else " no-port-reset"))
        return self._drive(run, "resume" if action == FINISH else "detect")

    def retry(self) -> Optional[Result]:
        """Run the last failed flow again from the step that makes sense."""
        if self._retry is None:
            return None
        run, start = self._retry
        self.log("job", "retry %s %s from %s" % (run.action, run.pad or "(any pad)", start))
        return self._drive(run, start)

    def _drive(self, run: _Run, state: str) -> Result:
        try:
            result = self._drive_states(run, state)
            self.log("result", "%s %s%s" % (result.outcome, result.step.id if result.step else "",
                                            ", written" if result.written else ""))
            return result
        finally:
            # A waiting administrator helper never outlives the flow that started it.
            try:
                self.ports.kb16_release()
            except Exception:  # noqa: BLE001 - tidying up must not hide the result
                pass
            # Nor does a downloaded image (DOIO's KB16 firmware): its hash was
            # checked right before the write, and nothing after the write reads
            # it. A retry that needs it again downloads it again.
            if getattr(run.image, "temporary", False):
                try:
                    self.ports.discard_image(run.image)
                except Exception:  # noqa: BLE001 - tidying up must not hide the result
                    pass

    def _drive_states(self, run: _Run, state: str) -> Result:
        self._retry = None
        handlers = {
            "detect": self._detect, "resume": self._resume, "prepare": self._prepare,
            "confirm": self._confirm, "enter": self._enter,
            "instruct_key_hold": self._instruct_key_hold,
            "wait_bootloader": self._wait_bootloader, "ensure_driver": self._ensure_driver,
            "backup": self._backup, "identity_check": self._identity_check,
            "write": self._write, "finish_check": self._finish_check, "finish": self._finish,
            "instruct_replug": self._instruct_replug,
            "wait_app_mode": self._wait_app_mode, "verify": self._verify,
            "done": self._done,
        }
        try:
            while state is not None:
                state = handlers[state](run)
        except _Stop as stop:
            step = stop.step
            if run.write_started and stop.step.outcome != DONE:
                step = replace(step, body=step.body.replace(UNCHANGED, "").strip())
            self._emit(run, step)
            if stop.retry_from is not None:
                self._retry = self._retry_run(run, stop)
            return Result(step.outcome or FAILED, step, tuple(run.trace), run.write_started)
        except Exception as exc:  # noqa: BLE001 - a bug or an OS surprise: say so plainly
            self.log("error", supportlog.describe(exc))
            body = ("Something unexpected went wrong. "
                    + ("" if run.write_started else UNCHANGED + " ")
                    + "Unplug the pad, plug it back in, and click Retry.")
            step = self._emit(run, Step("error", "Something went wrong", body, can_retry=True,
                                        outcome=FAILED, detail=repr(exc)))
            self._retry = (_Run(action=run.action, pad=run.pad,
                                image_override=run.image_override, is_retry=True,
                                backup_saved=run.backup_saved), "detect")
            return Result(FAILED, step, tuple(run.trace), run.write_started)
        return Result(DONE, self._last_step, tuple(run.trace), run.write_started)

    @staticmethod
    def _retry_run(run: _Run, stop: _Stop) -> Tuple[_Run, str]:
        if stop.retry_from in ("detect", "resume"):
            fresh = _Run(action=run.action, pad=run.pad or (run.app.pad if run.app else None),
                         image_override=run.image_override,
                         force_key_hold=stop.retry_kw.get("force_key_hold", run.force_key_hold),
                         is_retry=True, backup_saved=run.backup_saved)
            # detect finds a pad still in flashing mode and picks the way back in
            return fresh, "detect"
        run.trace = []
        return run, stop.retry_from

    # -- states --------------------------------------------------------------

    def _pick_pad(self, run: _Run, det: devices.Detection) -> List[devices.Found]:
        apps = det.app(run.pad)
        kinds = sorted({f.pad for f in apps})
        if len(kinds) > 1:
            raise _fail("choose_pad", "More than one pad found",
                        "Both a KB16 and a CV11 are plugged in. Unplug the one you don't "
                        "want to change, then click Retry.")
        if len(apps) > 1:
            raise _fail("two_pads", "Two of the same pad found",
                        "Two %ss are plugged in. Unplug one of them, then click Retry."
                        % NAME[apps[0].pad])
        return apps

    def _detect(self, run: _Run) -> str:
        self._emit(run, Step("detect", "Looking for your pad", "Make sure your pad is plugged in."))
        snap = self.ports.scan(hid=True)
        det = devices.classify(snap, seen=self.seen)
        apps = self._pick_pad(run, det)
        if not apps:
            # Retrying a failed step with the pad still in flashing mode, the pad
            # identified in normal mode by the run that failed: carry on from there.
            # (Never on a fresh run: a flashing-mode device that shows up later
            # could be another board.)
            for found in det.bootloaders(run.pad):
                if run.is_retry and found.pad in self._last:
                    if _written_kb16(self.ports.journal.read(), found.pad):
                        # written before the failure: finish it, never write again
                        run.pad = found.pad
                        return "resume"
                    run.app, run.probe = self._last[found.pad]
                    run.pad = found.pad
                    run.entry = "already"
                    run.baseline_refused = frozenset(r.ident for r in det.refused_bootloaders())
                    return "prepare"
            # A pad left in flashing mode by an unfinished flash: the note from
            # that run identifies it.
            note = self.ports.journal.read()
            in_boot = [f.pad for f in det.bootloaders()] + \
                      [r.pad for r in det.refused_bootloaders() if r.pad]
            for pad in in_boot:
                if note and note.get("pad") == pad and run.pad in (None, pad):
                    run.pad = pad
                    return "resume"
            if in_boot:
                raise _fail("in_flashing_mode", "Your pad is in flashing mode",
                            "Unplug the pad and plug it back in without holding anything, "
                            "then click Retry.")
            if det.refused:
                raise _fail("unsupported", "This device isn't supported",
                            "\n\n".join(r.reason for r in det.refused))
            raise _fail("no_pad", "No pad found",
                        "Plug in your DOIO KB16 or YMDK CV11, then click Retry. Use a USB "
                        "port on the PC itself, not a hub.")
        app = apps[0]
        # Another device already in this pad's kind of flashing mode would be
        # indistinguishable from the pad once it switches: refuse up front.
        anchored = devices.classify(snap, seen={app.pad})
        others = anchored.bootloaders(app.pad) + [
            r for r in anchored.refused_bootloaders()
            if app.pad == "kb16" and r.ident == devices.ident(*devices.KB16_BOOTLOADER)]
        if others:
            raise _fail("other_in_flashing_mode", "Another device is in flashing mode",
                        "Another device (%s) is already in flashing mode, and the flasher "
                        "couldn't tell it apart from your %s. Unplug it, then click Retry. %s"
                        % (others[0].ident, NAME[app.pad], UNCHANGED))
        # This pad is in normal mode and nothing of its kind is in flashing mode.
        self._forget_finished_note({app.pad})
        run.pad = app.pad
        run.app = app
        self.seen.add(app.pad)
        run.baseline_refused = frozenset(r.ident for r in det.refused_bootloaders())
        probe = self.ports.probe(app)
        run.probe = probe
        self._last[app.pad] = (app, probe)
        name = NAME[app.pad]
        if probe.kind == ping.UNREACHABLE:
            raise _fail("pad_busy", "Can't talk to your pad",
                        "Another program is using your %s, such as VIA or Vial in a browser. "
                        "Close it, then click Retry. %s" % (name, UNCHANGED),
                        detail=probe.error)
        if probe.kind == ping.NEWER and run.action in (FLASH, UPDATE):
            raise _fail("newer", "Your pad has newer firmware",
                        "Your %s already has a newer TUNLstack firmware than this flasher "
                        "carries. Download the latest flasher. %s" % (name, UNCHANGED),
                        can_retry=False)
        if run.action == UPDATE and probe.kind == ping.STOCK:
            raise _fail("not_ours", "Nothing to update",
                        "Your %s doesn't have TUNLstack's firmware yet. Use Flash instead. %s"
                        % (name, UNCHANGED), can_retry=False)
        if run.action == RESTORE and probe.kind == ping.STOCK and not run.image_override:
            raise _fail("already_stock", "Already original",
                        "Your %s already has its original firmware. %s" % (name, UNCHANGED),
                        can_retry=False)
        return "prepare"

    def _resume(self, run: _Run) -> str:
        note = self.ports.journal.read()
        pad = run.pad or (note or {}).get("pad")
        if not note or note.get("pad") != pad or pad not in NAME:
            raise _fail("bootloader_unknown", "A pad is in flashing mode",
                        "The flasher can't tell which pad this is. Unplug it, wait a few "
                        "seconds, and plug it back in without holding anything. Then click "
                        "Retry.", retry_from="detect")
        # The note was written by an earlier run that identified this pad in
        # normal mode, within the last day: that is what anchors it now.
        run.resumed = True
        self.seen.add(pad)
        snap = self.ports.scan(hid=False)
        det = devices.classify(snap, seen={pad})
        if not det.bootloaders(pad):
            raise _fail("not_in_flashing_mode", "Your pad isn't in flashing mode",
                        "Plug the pad in. If it works normally again, start over with "
                        "Flash or Restore original.", retry_from="detect")
        run.pad = pad
        run.app = devices.Found(pad, devices.APP, note.get("app_ident") or devices.OURS[pad], None)
        run.probe = ping.Probe(pad, "resume", None)       # never backed up: it's half-written
        if run.action == FINISH:
            run.action = note.get("action") if note.get("action") in (FLASH, UPDATE, RESTORE) \
                else FLASH
        run.entry = "already"
        run.baseline_refused = frozenset(r.ident for r in det.refused_bootloaders())
        if _written_kb16(note, pad):
            # That run's dfu-util finished: the bootloader now waits in
            # dfuMANIFEST-WAIT-RESET, where it takes no new download. A USB reset
            # (or the replug) starts the firmware already on it. Asked to write
            # something else, nothing is started: the note stays as it is.
            written = note.get("action") if note.get("action") in (FLASH, UPDATE, RESTORE) \
                else FLASH
            if _family(run.action) != _family(written):
                raise _fail("finish_first", "Finish first",
                            "Your KB16 is waiting to restart with the %s firmware the flasher "
                            "already wrote, and it takes no other firmware until then. Click "
                            "Start over, then Finish. Once your pad works normally, you can "
                            "%s. %s" % ("original" if written == RESTORE else "new",
                                        "flash it" if written == RESTORE
                                        else "put back its original firmware", UNCHANGED),
                            can_retry=False, detail="written: %s" % written)
            run.action = written
            run.finish_only = True
            run.write_started = True
            return "confirm"
        return "prepare"

    def _prepare(self, run: _Run) -> str:
        pad = run.pad
        try:
            if run.action == RESTORE:
                if run.image_override:
                    run.image = self.ports.file_image(pad, run.image_override)
                else:
                    self._emit(run, Step("prepare", "Getting the original firmware",
                                         "KB16: downloading DOIO's original firmware."
                                         if pad == "kb16" else
                                         "Reading the backup of your CV11's original "
                                         "firmware."))
                    run.image = self.ports.restore_image(pad)
            else:
                run.image = self.ports.firmware_image(pad)
        except restore.RestoreError as exc:
            raise _fail("restore_unavailable", "Can't restore yet", str(exc),
                        can_retry=exc.retry)
        except bundle.BundleError as exc:
            raise _fail("image_bad", "This flasher is incomplete", str(exc) + " " + UNCHANGED,
                        can_retry=False)
        return "confirm"

    def _confirm(self, run: _Run) -> str:
        pad = run.pad
        if run.finish_only:
            title = "Finish %s your %s" % ("restoring" if run.action == RESTORE else "flashing",
                                         NAME[pad])
            body = "The firmware is already written. The pad only needs to restart."
            if self.port_reset:
                body += (" Windows will ask for permission once, so the flasher can restart "
                         "the pad's USB connection.")
            step = self._emit(run, Step("confirm", title, body))
            if not self.confirm(step):
                raise _Stop(Step("declined", "Cancelled",
                                 "Your pad stays in flashing mode until it restarts. Run the "
                                 "flasher again, or unplug the pad and plug it back in.",
                                 outcome=DECLINED), retry_from=None)
            return "finish_check"
        if run.action == RESTORE:
            title = "Restore your %s" % NAME[pad]
            body = "The flasher will put the original firmware back on your %s." % FULL_NAME[pad]
        else:
            verb = "Finish flashing" if run.resumed else (
                "Flash" if run.probe.kind == ping.STOCK else "Update")
            title = "%s your %s" % (verb, NAME[pad])
            body = "The flasher will put TUNLstack's firmware on your %s." % FULL_NAME[pad]
            if run.probe.kind == ping.STOCK:
                body += (" First it saves what it needs to undo this, in a backups folder "
                         "on this PC.")
        detail = "image: %s\nsha256: %s" % (getattr(run.image, "path", ""),
                                             getattr(run.image, "sha256", ""))
        step = self._emit(run, Step("confirm", title, body, detail=detail))
        if not self.confirm(step):
            raise _Stop(Step("declined", "Cancelled", UNCHANGED, outcome=DECLINED),
                        retry_from=None)
        return "enter"

    def _enter(self, run: _Run) -> str:
        if run.entry == "already":
            return "wait_bootloader"
        ours = run.probe.kind in (ping.TUNL, ping.STALE, ping.NEWER)
        if ours and not run.force_key_hold:
            self._emit(run, Step("send_boot", "Switching your pad to flashing mode",
                                 "This takes a few seconds. Don't unplug the pad."))
            if ping.boot_ok(self.ports.send_boot(run.app)):
                run.entry = "boot"
                return "wait_bootloader"
        return "instruct_key_hold"

    def _instruct_key_hold(self, run: _Run) -> str:
        pad = run.pad
        self._emit(run, Step("instruct_key_hold", "Put your pad in flashing mode",
                             HOLD_BODY[pad], image=HOLD_IMAGE[pad]))
        run.entry = "key_hold"
        return "wait_bootloader"

    def _wait_bootloader(self, run: _Run) -> str:
        pad = run.pad
        timeout = {"boot": BOOT_WAIT_S, "already": ALREADY_WAIT_S}.get(run.entry, KEY_HOLD_WAIT_S)
        self._emit(run, Step("wait_bootloader", "Waiting for flashing mode",
                             "Waiting for your %s to switch to flashing mode." % NAME[pad]))
        deadline = self.ports.monotonic() + timeout
        app_gone = run.entry == "already"
        other = None
        while True:
            snap = self.ports.scan(hid=False)
            det = devices.classify(snap, seen={pad})
            if not devices.app_present(snap, run.app.ident):
                app_gone = True
            for refused in det.refused_bootloaders():
                if refused.ident not in run.baseline_refused:
                    raise _abort("identity_mismatch", refused.reason,
                                 detail="expected a %s bootloader, saw %s" % (pad, refused.ident))
            found = det.bootloaders(pad)
            if len(found) > 1:
                raise _abort("identity_mismatch",
                             "More than one device went into %s-style flashing mode, so the "
                             "flasher can't tell which one is your pad. Unplug the others, "
                             "then start again." % NAME[pad],
                             detail=", ".join(str(f.path_or_drive) for f in found))
            if found and app_gone:
                run.boot = found[0]
                return "ensure_driver" if pad == "kb16" else "backup"
            if found:
                other = found[0]
            if self.ports.monotonic() >= deadline:
                break
            self.ports.sleep(POLL_S)
        if other is not None:
            raise _abort("identity_mismatch",
                         "A device went into flashing mode, but the %s the flasher checked "
                         "is still plugged in and working normally, so this is a different "
                         "device. Unplug every other keyboard or pad you don't want to "
                         "change, then start again." % NAME[pad],
                         detail="bootloader %s appeared while %s stayed present"
                                % (other.ident, run.app.ident))
        if run.entry in ("boot", "already") and not run.boot_fallback_used:
            run.boot_fallback_used = True
            return "instruct_key_hold"
        raise _fail("not_in_bootloader", "Your pad didn't go into flashing mode",
                    "Unplug the pad. Then %s before you plug it back in, and keep holding "
                    "until the window moves on. Click Retry to try again. %s"
                    % (HOLD_SHORT[pad], UNCHANGED), force_key_hold=True)

    def _ensure_driver(self, run: _Run) -> str:
        if (run.boot.service or "").lower() == "winusb" or self.ports.kb16_driver_ready():
            return "backup"
        if run.driver_installed:
            raise _fail("driver_inactive", "The USB driver isn't working yet",
                        "The driver was installed, but the pad still can't be reached in "
                        "flashing mode. Plug the pad into another USB port on the PC itself, "
                        "then click Retry. " + UNCHANGED, force_key_hold=True)
        body = ("Windows will ask for permission once. Click Yes. This installs a USB driver "
                "for the KB16's flashing mode, once on this PC.")
        if self.port_reset:
            body += (" It also lets the flasher restart the pad at the end, so you won't "
                     "need to unplug it.")
        self._emit(run, Step("ensure_driver", "Installing a USB driver", body))
        res = self.ports.kb16_install_driver(stay=self.port_reset)
        run.admin_helper = bool(res.helper)
        if res.status == kb16.DRIVER_DECLINED:
            raise _fail("driver_declined", "The USB driver wasn't installed",
                        "The USB driver wasn't installed. " + UNCHANGED + " Click Retry and "
                        "choose Yes when Windows asks.", force_key_hold=True)
        if res.status == kb16.DRIVER_MISSING:
            raise _fail("driver_missing", "This flasher is incomplete",
                        "The USB driver installer is missing. Download the flasher again. "
                        + UNCHANGED, can_retry=False, detail=res.detail)
        if res.status == kb16.DRIVER_REFUSED:
            raise _fail("driver_refused", "This flasher is damaged",
                        "The USB driver installer in this flasher didn't pass its check, so "
                        "it wasn't run. Download the flasher again. " + UNCHANGED,
                        can_retry=False, detail=res.detail)
        if res.status == kb16.DRIVER_FAILED and not res.ready:
            raise _fail("driver_failed", "The USB driver wasn't installed",
                        "The USB driver install didn't finish. " + UNCHANGED + " Click Retry "
                        "to try again.", detail=res.detail, force_key_hold=True)
        run.driver_installed = True
        if res.ready:
            return "backup"
        # Windows asked while the pad sat in flashing mode; it has most likely
        # gone back to normal. One more key-hold and the driver is in place.
        return "instruct_key_hold"

    def _backup(self, run: _Run) -> str:
        # Before anything is first written over a stock pad's firmware: a flash,
        # or a command-line --from image.
        if run.probe.kind != ping.STOCK or not (run.action == FLASH or run.image_override):
            return "identity_check"
        store = self.ports.backups
        pad = run.pad
        if store.has_backup(pad):
            return "identity_check"
        folder = str(store.folder)
        self._emit(run, Step("backup", "Saving your pad's original firmware",
                             ("Saving a copy of the firmware on your CV11 in %s." % folder)
                             if pad == "cv11" else
                             ("Noting which original DOIO firmware is on your KB16, in %s."
                              % folder)))
        try:
            if pad == "kb16":
                saved = store.backup_kb16(run.app.ident)
            else:
                saved = store.backup_cv11(run.boot.path_or_drive)
        except backup.BackupError as exc:
            self.log("backup", "failed (%s)" % getattr(exc, "kind", backup.OTHER))
            raise _fail("backup_failed", "Couldn't save a backup",
                        "The flasher couldn't save a copy of your pad's original firmware, "
                        "so it didn't write anything. %s %s"
                        % (UNCHANGED, self._backup_advice(getattr(exc, "kind", None), folder)),
                        detail=str(exc))
        if saved:
            run.backup_saved = os.path.dirname(saved)
        return "identity_check"

    @staticmethod
    def _backup_advice(kind: Optional[str], folder: str) -> str:
        if kind == backup.BLOCKED:
            return RANSOMWARE_PROTECTION % folder
        if kind == backup.FULL:
            return "The disk is full. Make some room on it, then click Retry."
        if kind == backup.READ:
            return ("The flasher couldn't read the firmware off your pad. Unplug the pad, "
                    "plug it back in, and click Retry.")
        return "Click Retry. If it happens again, Details shows what Windows said."

    def _identity_check(self, run: _Run) -> str:
        pad = run.pad
        self._emit(run, Step("identity_check", "Checking", "Checking the pad and the file."))
        if self.ports.sha256_file(run.image.path) != run.image.sha256:
            raise _fail("image_changed", "The firmware file changed",
                        "The firmware file changed since it was checked, so it wasn't "
                        "written. " + UNCHANGED, can_retry=True)
        snap = self.ports.scan(hid=False)
        det = devices.classify(snap, seen={pad})
        for refused in det.refused_bootloaders():
            if refused.ident not in run.baseline_refused:
                raise _abort("identity_mismatch", refused.reason)
        if pad == "kb16":
            # dfu-util picks by 1EAF:0003; no other device of that id may be present.
            maple = [d for d in snap.usb if (d.vid, d.pid) == devices.KB16_BOOTLOADER]
            if any(d.rev != devices.KB16_BOOTLOADER_BCD for d in maple) or len(maple) > 1:
                raise _abort("identity_mismatch", devices.R_MAPLE_OTHER)
        if pad == "cv11":
            root = run.boot.path_or_drive
            info = self.ports.read_uf2_info(root)
            if info is None:
                raise _fail("left_flashing_mode", "Your pad left flashing mode",
                            "The pad's flashing-mode drive went away before anything was "
                            "written. " + UNCHANGED + " Click Retry.", force_key_hold=True)
            if not devices.uf2_info_matches(info):
                raise _abort("identity_mismatch", devices.R_UF2_OTHER)
            if devices.app_present(snap, run.app.ident) and run.entry != "already":
                raise _abort("identity_mismatch",
                             "The CV11 the flasher checked is still plugged in and working "
                             "normally, so the flashing-mode drive belongs to a different "
                             "device.")
        return "write"

    def _note(self, run: _Run, **extra: Any) -> None:
        self.ports.journal.write(dict({"pad": run.pad, "action": run.action,
                                       "app_ident": run.app.ident,
                                       "image_sha256": run.image.sha256}, **extra))

    def _write(self, run: _Run) -> str:
        pad = run.pad
        self._note(run)
        run.write_started = True
        self._emit(run, Step("write", "Writing the firmware",
                             "Don't unplug the pad. This takes under a minute.", progress=0.0))
        if pad == "kb16":
            def attempt(i: int, n: int) -> None:
                if i > 1:
                    self._emit(run, Step("write", "Writing the firmware",
                                         "Waiting for the pad (try %d of %d)." % (i, n),
                                         progress=(i - 1) / float(n)))
            res = self.ports.kb16_flash(run.image.path, attempt)
            if not res.ok:
                raise _fail("write_failed", "The firmware wasn't written",
                            "The pad left flashing mode before the flasher could write. "
                            "Unplug it, then %s while you plug it back in, keep holding, and "
                            "click Retry." % HOLD_SHORT[pad],
                            detail=res.output, force_key_hold=True)
        else:
            res = self.ports.cv11_flash(run.image.path, run.boot.path_or_drive)
            if not res.ok:
                raise _fail("write_failed", "The firmware wasn't written",
                            "Copying the firmware to the pad failed. Unplug the pad, then %s "
                            "while you plug it back in, and click Retry." % HOLD_SHORT[pad],
                            detail=res.error, force_key_hold=True)
        # The write is complete: a flasher closed from here on resumes with the
        # restart only (``finish_only``), never a second write.
        self._note(run, written=True)
        self._emit(run, Step("write", "Writing the firmware", "Written.", progress=1.0))
        if pad == "kb16" and self.port_reset:
            return "finish"
        return "instruct_replug"

    def _finish_check(self, run: _Run) -> str:
        """A KB16 written by an earlier run: its port is reset only when the
        bootloader is still there and the only 1EAF:0003 device; otherwise (and
        with ``port_reset`` off) the replug."""
        pad = run.pad
        snap = self.ports.scan(hid=False)
        found = devices.classify(snap, seen={pad}).bootloaders(pad)
        maple = [d for d in snap.usb if (d.vid, d.pid) == devices.KB16_BOOTLOADER]
        if self.port_reset and len(found) == 1 and len(maple) == 1:
            run.boot = found[0]
            return "finish"
        return "instruct_replug"

    def _finish(self, run: _Run) -> str:
        """KB16: the new firmware starts only after a USB bus reset. The pad's
        USB port is reset: by the helper the driver install's prompt started, or
        through one administrator prompt now. The replug stays the way out when
        that is declined or fails, or the pad doesn't come back in FINISH_WAIT_S."""
        if run.admin_helper:
            body = ("Restarting the pad's USB connection, so you don't need to unplug it.")
        else:
            body = ("Windows will ask for permission. Click Yes. This restarts the pad's USB "
                    "connection, so you don't need to unplug it.")
        self._emit(run, Step("finish", "Starting the new firmware", body))
        status = self.ports.kb16_finish(run.boot.path_or_drive)
        if status != kb16.FINISH_SENT:
            return "instruct_replug"
        deadline = self.ports.monotonic() + FINISH_WAIT_S
        want = devices.OURS[run.pad] if run.action != RESTORE else None
        while True:
            det = devices.classify(self.ports.scan(hid=True), seen=self.seen)
            apps = [f for f in det.app(run.pad) if want is None or f.ident == want]
            if apps:
                run.after = apps[0]
                return "verify"
            if self.ports.monotonic() >= deadline:
                return "instruct_replug"
            self.ports.sleep(POLL_S)

    def _instruct_replug(self, run: _Run) -> str:
        self._emit(run, Step("instruct_replug", "Unplug your pad and plug it back in",
                             "Unplug the pad, wait a moment, and plug it back in once. "
                             "Don't hold any key."))
        return "wait_app_mode"

    def _wait_app_mode(self, run: _Run) -> str:
        pad = run.pad
        deadline = self.ports.monotonic() + APP_WAIT_S
        want = devices.OURS[pad] if run.action != RESTORE else None
        while True:
            det = devices.classify(self.ports.scan(hid=True), seen=self.seen)
            apps = [f for f in det.app(pad) if want is None or f.ident == want]
            if apps:
                run.after = apps[0]
                return "verify"
            if self.ports.monotonic() >= deadline:
                break
            self.ports.sleep(POLL_S)
        raise _fail("no_return", "Your pad didn't come back",
                    "Unplug the pad and plug it back in once more. If nothing happens, try "
                    "another USB port on the PC itself, or another cable. Then click Retry.",
                    retry_from="wait_app_mode")

    def _verify(self, run: _Run) -> str:
        want = ping.STOCK if run.action == RESTORE else ping.TUNL
        probe = None
        for _ in range(VERIFY_TRIES):
            probe = self.ports.probe(run.after)
            if probe.kind != ping.UNREACHABLE:
                break
            self.ports.sleep(1.0)
        if run.image_override:
            # A file the person chose: coming back in normal mode is the check;
            # what its firmware answers is theirs to judge.
            self._last[run.pad] = (run.after, probe)
            return "done"
        if probe.kind != want:
            if run.action == RESTORE:
                body = ("The pad is back, but it still answers as TUNLstack's firmware. "
                        "Click Retry to check again.")
            else:
                body = ("The pad is back, but it isn't answering as TUNLstack's firmware. "
                        "Unplug it and plug it back in, then click Retry to check again.")
            raise _fail("verify_failed", "Couldn't confirm the new firmware", body,
                        detail="PING verdict: %s" % probe.kind, retry_from="wait_app_mode")
        self._last[run.pad] = (run.after, probe)
        return "done"

    def _done(self, run: _Run) -> None:
        self.ports.journal.clear()
        if run.action == RESTORE:
            body = ("Done. Your pad has its original firmware again. It works with VIA or "
                    "Vial as it did before.")
        else:
            body = "Done. Your keys light up whenever TUNLstack 1.0.1 or later is running."
        if run.backup_saved:
            if run.pad == "cv11":
                body += ("\n\nThe firmware your CV11 came with is saved in this folder:\n%s\n"
                         "Keep it. It's the only way to put that firmware back."
                         % run.backup_saved)
            else:
                body += ("\n\nA note of which firmware your KB16 came with is saved in this "
                         "folder:\n%s" % run.backup_saved)
        self._last_step = self._emit(run, Step("done", "Done", body, outcome=DONE))
        return None


class RealPorts:
    """The live system: Windows devices, the bundled helpers, the real folders."""

    def __init__(self, firmware_dir: Optional[str] = None, vendor_dir: Optional[str] = None,
                 backup_folder: Optional[str] = None, journal_file: Optional[str] = None,
                 hid_module: Any = None, owner_window: Optional[int] = None,
                 legacy_backup_folders: Optional[List[str]] = None,
                 log_file: Optional[str] = None) -> None:
        self.firmware_dir = firmware_dir
        self.vendor_dir = vendor_dir
        # The window every administrator prompt belongs to, so Windows shows the
        # prompt in front: the flasher's window (ui.py sets it once the window is
        # up), or the console the command line runs in. None: no owner.
        self.owner_window = owner_window
        self._hid = hid_module
        self._backup_folder = backup_folder
        # Earlier builds saved to Documents: read there too (only by default;
        # a caller that names the backup folder names every folder).
        self._legacy_backup_folders = legacy_backup_folders
        self._journal_file = journal_file
        self._log_file = log_file
        self._log: Optional[supportlog.Log] = None
        self._backups = None
        self._journal = None
        self._helper: Optional[adminhelper.Helper] = None

    @property
    def backups(self) -> backup.BackupStore:
        if self._backups is None:
            legacy = self._legacy_backup_folders
            if legacy is None:
                legacy = [] if self._backup_folder else backup.legacy_backup_dirs()
            self._backups = backup.BackupStore(self._backup_folder or backup.backup_dir(),
                                               legacy=legacy)
        return self._backups

    @property
    def log(self) -> Optional[supportlog.Log]:
        """The support log in the flasher's app-data folder (supportlog.py)."""
        if self._log is None:
            self._log = supportlog.Log(self._log_file) if self._log_file else \
                supportlog.default()
        return self._log

    @property
    def journal(self) -> backup.Journal:
        if self._journal is None:
            self._journal = backup.Journal(self._journal_file or backup.journal_path())
        return self._journal

    def scan(self, hid: bool = True) -> devices.Snapshot:
        return devices.scan(hid=hid, hid_module=self._hid)

    def probe(self, found: devices.Found) -> ping.Probe:
        return ping.probe(found.path_or_drive, found.pad, hid=self._hid)

    def send_boot(self, found: devices.Found) -> str:
        return ping.send_boot(found.path_or_drive, hid=self._hid)

    def _dfu(self) -> Optional[str]:
        return bundle.dfu_util(self.vendor_dir)

    def kb16_driver_ready(self) -> bool:
        return kb16.driver_ready(dfu=self._dfu())

    def kb16_install_driver(self, stay: bool = False) -> kb16.DriverResult:
        """The driver, through the elevated helper (adminhelper.py), which runs a
        checked copy of the installer from an administrators-only folder.
        ``stay``: the helper then waits to reset the pad's port after the write
        (one prompt for both); otherwise it is let go at once."""
        self.kb16_release()
        start = functools.partial(kb16.elevate_start, owner=self.owner_window)
        res, helper = adminhelper.install_driver(vendor_dir=self.vendor_dir, dfu=self._dfu(),
                                                 start=start)
        if stay:
            self._helper = helper
            return res
        if helper is not None:
            helper.stop()
        return replace(res, helper=False)

    def kb16_flash(self, path: str, on_attempt: Callable[[int, int], None]) -> kb16.FlashResult:
        return kb16.flash(path, dfu=self._dfu(), on_attempt=on_attempt,
                          locate=lambda: None)

    def kb16_finish(self, instance_id: str) -> str:
        if self._helper is not None:
            return self._helper.cycle(instance_id)          # no second prompt
        return kb16.finish_without_replug(
            instance_id, elevate=functools.partial(kb16.elevate, owner=self.owner_window))

    def kb16_release(self) -> None:
        helper, self._helper = self._helper, None
        if helper is not None:
            helper.stop()

    def cv11_flash(self, path: str, drive: str) -> cv11.CopyResult:
        return cv11.flash(path, drive)

    def read_uf2_info(self, drive: str) -> Optional[str]:
        return cv11.read_info(drive)

    def firmware_image(self, pad: str) -> bundle.Image:
        return bundle.load_image(pad, self.firmware_dir)

    def restore_image(self, pad: str) -> restore.RestoreImage:
        if pad == "kb16":
            workdir = os.path.join(tempfile.gettempdir(), "tunlpadflash")
            return restore.kb16_image(self.backups, workdir)
        return restore.cv11_image(self.backups)

    def file_image(self, pad: str, path: str) -> restore.RestoreImage:
        return restore.file_image(pad, path)

    def discard_image(self, image: restore.RestoreImage) -> None:
        """Delete a downloaded image, and its folder when that leaves it empty."""
        if not getattr(image, "temporary", False):
            return                                # a backup or the person's own file: never
        try:
            os.remove(image.path)
        except OSError:
            pass
        try:
            os.rmdir(os.path.dirname(image.path))
        except OSError:
            pass

    def sha256_file(self, path: str) -> str:
        return bundle.sha256_file(path)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def monotonic(self) -> float:
        return time.monotonic()
