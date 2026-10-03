"""Spike: start a pad's new firmware with no cable replug, by resetting its USB port.

Not part of the flasher program. Run from the flasher folder:

    python -m spike.port_cycle --pad cv11 --dry-run
    python -m spike.port_cycle --pad cv11 --method cycle --elevate --watch 20
    python -m spike.port_cycle --pad kb16 --method restart --elevate --watch 20
    python -m spike.port_cycle --instance-id "USB\\VID_1EAF&PID_0003\\..." --dry-run

Two routes; both need an administrator on Windows 8 and later.

cycle    IOCTL_USB_HUB_CYCLE_PORT on the pad's port of its parent hub
         (tunlpadflash/usbport.py). The hub driver reports the device gone and
         enumerates the port again, starting with a port reset. VBUS stays on:
         the pad's chip keeps running and only sees a bus reset.
restart  pnputil /restart-device <instance id>: the device stack is torn down
         and started again.

--dry-run needs no elevation and changes nothing. It prints the device instance
id, the parent hub, the hub's device path, the port number, the hub's power
switching mode and what the hub reports connected on each of its ports.

Target choice with --pad: the pad's own identities first (CV11: flashing mode
1209:DB42, then normal mode; KB16: flashing mode 1EAF:0003 only). For the CV11
only, else exactly one failed-enumeration node (VID 0000, Windows' "Unknown USB
Device"). A port holding a DOIO pad in normal mode is never reset.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence

HERE = os.path.dirname(os.path.abspath(__file__))
FLASHER = os.path.dirname(HERE)
if FLASHER not in sys.path:
    sys.path.insert(0, FLASHER)

from tunlpadflash import devices, kb16, usbport  # noqa: E402

FAILED_VID = 0x0000
PAD_IDS = {
    "cv11": ((0x1209, 0xDB42), (0x45D4, 0x1102), (0x45D4, 0x1101), (0x4D5D, 0x1101)),
    "kb16": ((0x1EAF, 0x0003),),
}
#: Pads whose post-flash state is a failed enumeration (CV11: "Unknown USB Device
#: (Device Descriptor Request Failed)"). The KB16 stays enumerated as 1EAF:0003.
FAILED_FALLBACK = ("cv11",)
APP_IDS = {"cv11": ((0x45D4, 0x1102), (0x45D4, 0x1101), (0x4D5D, 0x1101)),
           "kb16": ((0xD010, 0x1601), (0xFEED, 0x6060))}
CONNECTION_STATUS = {0: "NoDeviceConnected", 1: "DeviceConnected",
                     2: "DeviceFailedEnumeration", 3: "DeviceGeneralFailure",
                     4: "DeviceCausedOvercurrent", 5: "DeviceNotEnoughPower",
                     6: "DeviceNotEnoughBandwidth", 7: "DeviceHubNestedTooDeeply",
                     8: "DeviceInLegacyHub", 9: "DeviceEnumerating", 10: "DeviceReset"}
SPEED = {0: "low", 1: "full", 2: "high", 3: "super"}
POWER_SWITCHING = {0: "ganged", 1: "per-port", 2: "none", 3: "none"}


class ToolError(Exception):
    """Nothing was changed; the message says why."""


@dataclass(frozen=True)
class Node:
    instance_id: str
    vid: int
    pid: int
    problem: int = 0


def pick_target(pad: str, nodes: Sequence[Node]) -> Node:
    """The one device node to reset for ``pad``. A pad identity beats a failed
    enumeration node; two candidates of the same rank are refused."""
    if pad not in PAD_IDS:
        raise ToolError("unknown pad %r" % pad)
    for vid, pid in PAD_IDS[pad]:
        hits = [n for n in nodes if (n.vid, n.pid) == (vid, pid)]
        if len(hits) > 1:
            raise ToolError("more than one %04X:%04X device; unplug the others" % (vid, pid))
        if hits:
            return hits[0]
    if pad in FAILED_FALLBACK:
        failed = [n for n in nodes if n.vid == FAILED_VID]
        if len(failed) == 1:
            return failed[0]
        if len(failed) > 1:
            raise ToolError("more than one failed-enumeration device; pass --instance-id")
    raise ToolError("no %s device to reset is present" % pad)


def expected_identity(target: Node) -> Optional[tuple]:
    """What the hub must report on the port: the node's own identity, or none
    for a failed-enumeration node (the hub then reports 0000:0000)."""
    return None if target.vid == FAILED_VID else (target.vid, target.pid)


def present_nodes(win: usbport.Win) -> List[Node]:
    out = []
    for d in devices.usb_devices():
        try:
            prob = win.problem(win.locate(d.instance_id)) or 0
        except usbport.PortError:
            prob = 0
        out.append(Node(d.instance_id, d.vid, d.pid, prob))
    return out


def describe_hub(win: usbport.Win, h, mark: int, say: Callable[[str], None]) -> None:
    info = win.hub_info(h)
    if info is None:
        say("hub: node information unavailable")
        return
    ports, chars = info
    say("hub: %d ports, wHubCharacteristics=0x%04X, power switching=%s"
        % (ports, chars, POWER_SWITCHING[chars & 0x3]))
    for port in range(1, ports + 1):
        st = win.port_state(h, port)
        if st is None or st.status == usbport.STATUS_NONE:
            continue
        say("  port %2d: %04X:%04X %-24s speed=%s addr=%d%s"
            % (port, st.vid, st.pid, CONNECTION_STATUS.get(st.status, str(st.status)),
               SPEED.get(st.speed, st.speed), st.address,
               "   <-- target" if port == mark else ""))


def watch(win: usbport.Win, pad: str, seconds: float, say: Callable[[str], None]) -> bool:
    want = set(APP_IDS.get(pad, ()))
    mine_ids = want | set(PAD_IDS.get(pad, ()))
    t0 = time.monotonic()
    last = None
    while True:
        nodes = present_nodes(win)
        mine = sorted("%04X:%04X%s" % (n.vid, n.pid, " problem %d" % n.problem if n.problem else "")
                      for n in nodes if (n.vid, n.pid) in mine_ids or n.vid == FAILED_VID)
        if mine != last:
            say("  t=%5.1fs %s" % (time.monotonic() - t0, ", ".join(mine) or "(none)"))
            last = mine
        if any((n.vid, n.pid) in want for n in nodes):
            return True
        if time.monotonic() - t0 >= seconds:
            return False
        time.sleep(0.25)


def elevate_self(argv: List[str], say: Callable[[str], None]) -> int:
    """Re-run this module through the administrator prompt; relay its log."""
    log = os.path.join(tempfile.gettempdir(), "tunlpad-port-cycle-%d.log" % os.getpid())
    child = [a for a in argv if a != "--elevate"] + ["--log", log]
    params = subprocess.list2cmdline(["-m", "spike.port_cycle"] + child)
    status, code = kb16.elevate(sys.executable, params, FLASHER)
    say("elevation: %s (exit %s)" % (status, code))
    if os.path.isfile(log):
        with open(log, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh.read().splitlines():
                say("[admin] " + line)
    return 0 if status == kb16.ELEVATE_RAN and code == 0 else 1


def main(argv: Optional[List[str]] = None) -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog="python -m spike.port_cycle")
    who = ap.add_mutually_exclusive_group(required=True)
    who.add_argument("--pad", choices=sorted(PAD_IDS))
    who.add_argument("--instance-id")
    ap.add_argument("--method", choices=("cycle", "restart"), default="cycle")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--elevate", action="store_true",
                    help="ask for administrator permission and do the reset there")
    ap.add_argument("--watch", type=float, default=0.0,
                    help="seconds to wait for the pad's normal mode afterwards")
    ap.add_argument("--log", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    log_fh = open(args.log, "w", encoding="utf-8") if args.log else None

    def say(line: str) -> None:
        print(line, flush=True)
        if log_fh is not None:
            log_fh.write(line + "\n")
            log_fh.flush()

    try:
        win = usbport.Win()
        say("elevated: %s" % win.is_admin())
        nodes = present_nodes(win)
        if args.instance_id:
            match = [n for n in nodes if n.instance_id.lower() == args.instance_id.lower()]
            if not match:
                raise ToolError("no present device %s" % args.instance_id)
            target = match[0]
        else:
            target = pick_target(args.pad, nodes)
        res = usbport.resolve(target.instance_id, win)
        say("target: %s (%04X:%04X, problem %d)"
            % (target.instance_id, target.vid, target.pid, target.problem))
        say("parent hub: %s" % res.hub_instance_id)
        say("hub path: %s" % res.hub_path)
        say("port: %d (%s)" % (res.port, res.location))
        h = win.open_hub(res.hub_path)
        try:
            describe_hub(win, h, res.port, say)
            state = win.port_state(h, res.port)
            if state is None:
                raise ToolError("the hub would not report port %d" % res.port)
            usbport.check_port(state, expected_identity(target))
            say("port check: OK")
        finally:
            win.close(h)
        if args.method == "cycle":
            say("would send: IOCTL_USB_HUB_CYCLE_PORT (0x%08X) to port %d"
                % (usbport.IOCTL_USB_HUB_CYCLE_PORT, res.port))
        else:
            say("would run: pnputil /restart-device \"%s\"" % target.instance_id)
        if args.dry_run:
            say("dry run: nothing changed")
            return 0
        if args.elevate and not win.is_admin():
            return elevate_self(argv, say)
        t0 = time.monotonic()
        if args.method == "cycle":
            code, detail = usbport.cycle_instance(target.instance_id, expected_identity(target),
                                                  win)
            say("cycle: code %d, %s (%.2fs)" % (code, detail, time.monotonic() - t0))
        else:
            proc = subprocess.run(["pnputil", "/restart-device", target.instance_id],
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                  encoding="utf-8", errors="replace")
            say("pnputil exit %d: %s (%.2fs)" % (proc.returncode, (proc.stdout or "").strip(),
                                                 time.monotonic() - t0))
        if args.watch > 0:
            pad = args.pad or next((p for p, ids in PAD_IDS.items()
                                    if (target.vid, target.pid) in ids), "cv11")
            back = watch(win, pad, args.watch, say)
            say("normal mode back: %s" % back)
            return 0 if back else 2
        return 0
    except (ToolError, usbport.PortError) as exc:
        say("refused: %s" % exc)
        return 3
    finally:
        if log_fh is not None:
            log_fh.close()


if __name__ == "__main__":
    raise SystemExit(main())
