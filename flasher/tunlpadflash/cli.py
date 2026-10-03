"""Command line: the same flows the window runs, without the window.

    python -m tunlpadflash --list
    python -m tunlpadflash --flash   [--pad kb16|cv11] [--yes]
    python -m tunlpadflash --update  [--pad kb16|cv11] [--yes]
    python -m tunlpadflash --restore [--pad kb16|cv11] [--from FILE] [--yes]

--list only looks: it enumerates devices and sends each pad the PING command.
--from writes a firmware file you name (after the same identity checks) and
prints its SHA-256. It exists only here, never in the window.
--try-no-replug (KB16, experimental): after writing, reset the pad's USB port
through one administrator prompt instead of asking for a replug. The replug is
still asked for when the pad doesn't come back.

The flasher also runs itself, elevated, as ``--cycle-port <instance id> --expect
VID:PID`` (hidden): that resets one USB port and exits 0 (reset), 3 (refused:
not the expected device) or 4 (failed).

Exit codes: 0 done, 1 failed (see the message), 2 bad arguments, 3 stopped
for safety (wrong device; nothing written), 4 no pad found, 5 cancelled.
"""
from __future__ import annotations

import argparse
import sys
from typing import Any, Callable, List, Optional

from . import __version__, controller as C, devices, ping, usbport

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_ABORTED = 3
EXIT_NO_PAD = 4
EXIT_DECLINED = 5

_KIND_TEXT = {
    ping.TUNL: "TUNLstack firmware (protocol 0x%02X)",
    ping.STALE: "TUNLstack firmware, older version (protocol 0x%02X)",
    ping.NEWER: "TUNLstack firmware, newer than this flasher (protocol 0x%02X)",
}


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="tunlpadflash",
        description="Put TUNLstack's firmware on a DOIO KB16 (rev2) or YMDK CV11, "
                    "or put the original back.")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--list", action="store_true", help="show attached pads; changes nothing")
    mode.add_argument("--flash", action="store_true", help="put TUNLstack's firmware on a pad")
    mode.add_argument("--update", action="store_true",
                      help="update a pad that already has TUNLstack's firmware")
    mode.add_argument("--restore", action="store_true", help="put the original firmware back")
    mode.add_argument("--cycle-port", metavar="INSTANCE_ID", help=argparse.SUPPRESS)
    ap.add_argument("--expect", metavar="VID:PID", help=argparse.SUPPRESS)
    ap.add_argument("--try-no-replug", action="store_true",
                    help="KB16, experimental: after writing, restart the pad's USB port "
                         "(one administrator prompt) instead of asking for a replug")
    ap.add_argument("--pad", choices=("kb16", "cv11"), help="which pad, when both are plugged in")
    ap.add_argument("--yes", action="store_true", help="don't ask before writing")
    ap.add_argument("--from", dest="from_file", metavar="FILE",
                    help="with --restore: write this firmware file instead")
    ap.add_argument("--firmware-dir", help="folder with the firmware files and SHA256SUMS.txt")
    ap.add_argument("--vendor-dir", help="folder with dfu-util and the driver installer")
    ap.add_argument("--version", action="version", version="%(prog)s " + __version__)
    return ap


def _print_step(out: Any, step: C.Step) -> None:
    if step.id == "write" and step.progress not in (None, 0.0):
        out.write("   %s\n" % step.body)
        return
    out.write("\n== %s ==\n" % step.title)
    for line in step.body.splitlines():
        out.write("   %s\n" % line)
    if step.detail and (step.outcome is not None or step.id == "confirm"):
        for line in step.detail.splitlines():
            out.write("   [%s]\n" % line)
    out.flush()


def _confirm_fn(yes: bool, out: Any, stdin: Any) -> Callable[[C.Step], bool]:
    def confirm(step: C.Step) -> bool:
        if yes:
            return True
        if stdin is None or not getattr(stdin, "isatty", lambda: False)():
            out.write("   Not writing without confirmation: run again with --yes.\n")
            return False
        out.write("   Continue? [y/N] ")
        out.flush()
        answer = (stdin.readline() or "").strip().lower()
        return answer in ("y", "yes")
    return confirm


def _list(ctl: C.Controller, out: Any) -> int:
    survey = ctl.survey()
    out.write("TUNLstack pad flasher %s\n" % __version__)
    if not survey.pads and not survey.detection.refused:
        out.write("No pad found.\n")
        return EXIT_NO_PAD
    if survey.pads:
        out.write("Pads:\n")
    for status in survey.pads:
        f = status.found
        if f.mode == devices.APP:
            p = status.probe
            if p.kind == ping.STOCK:
                fw = "original firmware (not TUNLstack)"
            elif p.kind == ping.UNREACHABLE:
                fw = "unknown: couldn't open it (%s)" % p.error
            else:
                fw = _KIND_TEXT[p.kind] % p.proto
            out.write("  %-4s  normal mode    %-9s  %s\n" % (C.NAME[f.pad], f.ident, fw))
        else:
            extra = (" driver: %s" % (f.service or "none")) if f.pad == "kb16" else \
                    " drive %s" % f.path_or_drive
            out.write("  %-4s  flashing mode  %-9s %s\n" % (C.NAME[f.pad], f.ident, extra))
    if survey.detection.refused:
        out.write("Not used:\n")
        for r in survey.detection.refused:
            out.write("  %s (%s mode): %s\n" % (r.ident, "normal" if r.mode == devices.APP
                                                else "flashing", r.reason))
    return EXIT_OK if survey.pads else EXIT_NO_PAD


def _cycle_port(instance_id: str, expect: Optional[str], out: Any,
                cycle: Optional[Callable[..., Any]] = None) -> int:
    """The elevated half of ``kb16.finish_without_replug``: reset one USB port."""
    try:
        want = devices.parse_ident(expect) if expect else None
    except ValueError:
        return EXIT_USAGE
    code, detail = (cycle or usbport.cycle_instance)(instance_id, want)
    if out is not None:
        out.write("cycle-port: %s\n" % detail)
        out.flush()
    return {usbport.CYCLED: EXIT_OK, usbport.REFUSED: EXIT_ABORTED}.get(code, usbport.FAILED)


def _exit_code(result: C.Result) -> int:
    if result.outcome == C.DONE:
        return EXIT_OK
    if result.outcome == C.ABORTED:
        return EXIT_ABORTED
    if result.outcome == C.DECLINED:
        return EXIT_DECLINED
    if result.step.id == "no_pad":
        return EXIT_NO_PAD
    return EXIT_FAILED


def main(argv: Optional[List[str]] = None, ports: Any = None, out: Any = None,
         stdin: Any = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    out = out or sys.stdout
    stdin = sys.stdin if stdin is None else stdin
    try:
        args = _parser().parse_args(argv)
    except SystemExit as exc:
        return EXIT_USAGE if exc.code not in (0, None) else EXIT_OK
    if args.cycle_port:
        return _cycle_port(args.cycle_port, args.expect, out)
    if args.from_file and not args.restore:
        out.write("--from only goes with --restore.\n")
        return EXIT_USAGE
    if ports is None:
        ports = C.RealPorts(firmware_dir=args.firmware_dir, vendor_dir=args.vendor_dir)
    ctl = C.Controller(ports, on_step=lambda step: _print_step(out, step),
                       confirm=_confirm_fn(args.yes, out, stdin),
                       try_no_replug=args.try_no_replug)
    if args.list:
        return _list(ctl, out)
    if args.flash:
        action = C.FLASH
    elif args.update:
        action = C.UPDATE
    else:
        action = C.RESTORE
    if args.from_file and not args.pad:
        out.write("--from needs --pad kb16 or --pad cv11.\n")
        return EXIT_USAGE
    result = ctl.run(action, args.pad, image_override=args.from_file)
    if result.step.id == "choose_pad":
        out.write("   (Or run again with --pad kb16 or --pad cv11.)\n")
    return _exit_code(result)


if __name__ == "__main__":
    sys.exit(main())
