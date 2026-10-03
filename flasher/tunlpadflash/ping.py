"""The two commands the flasher sends over a pad's raw HID interface.

PING (0x7E) asks "whose firmware is this?". Only TUNLstack's firmware answers
with the magic 'T','U','N','L' followed by its protocol byte. Stock VIA/Vial
firmware answers 0xFF (UNHANDLED), or nothing at all, and both mean "stock".

BOOT (0x7C + 'B','O','O','T') asks TUNLstack's firmware to restart into its
flashing mode, so a pad that already runs it needs no key held while plugging
in. The pad usually detaches before the write call returns; that write error is
the expected success, not a failure.

The values are the same as firmware/tunl_protocol.h (tests/test_ping.py pins
them to that header). Wire shape: every report is 32 bytes; the host writes 33,
a leading 0x00 report ID first.

The HID module is injected (default: the bundled ``winhid``), so the tests run
with no pad attached.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Optional, Tuple

REPORT_LEN = 0x20
REPORT_ID = 0x00
CMD_BOOTLOADER = 0x7C
CMD_PING = 0x7E
EV_UNHANDLED = 0xFF
BOOT_MAGIC = b"BOOT"
PING_MAGIC = b"TUNL"

#: The protocol byte each pad's TUNLstack firmware answers with.
PROTOCOL = {"kb16": 0x02, "cv11": 0x03}

TUNL = "tunl"      # ours, the protocol this flasher carries
STALE = "stale"    # ours, an older protocol
NEWER = "newer"    # ours, a newer protocol than this flasher knows
STOCK = "stock"    # not ours: no magic, UNHANDLED, or silence
KINDS = (TUNL, STALE, NEWER, STOCK)

#: Not a verdict: the pad could not be opened or written to (another program
#: may hold it). Never treated as "stock", because "stock" decides whether the
#: firmware on the pad is saved as the original.
UNREACHABLE = "unreachable"

BOOT_SENT = "sent"
BOOT_DETACHED = "detached"      # the write failed because the pad already left
BOOT_UNREACHABLE = "unreachable"

PROBE_TIMEOUT_S = 0.6
READ_TIMEOUT_MS = 100
DRAIN_READ_TIMEOUT_MS = 1
DRAIN_MAX_READS = 64


@dataclass(frozen=True)
class Probe:
    pad: str
    kind: str                 # one of KINDS, or UNREACHABLE
    proto: Optional[int]
    error: str = ""


def _write(report: bytes) -> bytes:
    return bytes([REPORT_ID]) + report.ljust(REPORT_LEN, b"\x00")


def pack_ping() -> bytes:
    return _write(bytes([CMD_PING]))


def pack_boot() -> bytes:
    return _write(bytes([CMD_BOOTLOADER]) + BOOT_MAGIC)


def _frame(data: Any) -> bytes:
    raw = bytes(data or b"")
    return raw[:REPORT_LEN].ljust(REPORT_LEN, b"\x00")


def verdict(report: Optional[bytes], pad: str) -> Tuple[str, Optional[int]]:
    """(kind, proto) for one 32-byte answer to a PING, or None for silence."""
    if not report:
        return STOCK, None
    data = _frame(report)
    if data[0] != CMD_PING or data[1:5] != PING_MAGIC:
        return STOCK, None
    proto = data[5]
    expected = PROTOCOL[pad]
    if proto == expected:
        return TUNL, proto
    if proto < expected:
        return STALE, proto
    return NEWER, proto


def _hid(hid: Any) -> Any:
    if hid is not None:
        return hid
    from . import winhid
    return winhid


def _drain(dev: Any) -> None:
    for _ in range(DRAIN_MAX_READS):
        if not dev.read(REPORT_LEN, timeout_ms=DRAIN_READ_TIMEOUT_MS):
            return


def _await_answer(dev: Any, timeout_s: float,
                  clock: Callable[[], float]) -> Optional[bytes]:
    deadline = clock() + max(0.0, float(timeout_s))
    while True:
        remaining_ms = int((deadline - clock()) * 1000)
        if remaining_ms <= 0:
            return None
        data = dev.read(REPORT_LEN, timeout_ms=max(1, min(READ_TIMEOUT_MS, remaining_ms)))
        if not data:
            continue
        report = _frame(data)
        if report[0] in (CMD_PING, EV_UNHANDLED):
            return report
        # a key or knob edge, or an answer meant for another program: not ours


def probe(path: Any, pad: str, hid: Any = None, timeout_s: float = PROBE_TIMEOUT_S,
          clock: Callable[[], float] = time.monotonic) -> Probe:
    """Open, drain, PING, classify. Never raises; always closes the handle."""
    dev = None
    try:
        dev = _hid(hid).device()
        dev.open_path(path)
        _drain(dev)
        dev.write(pack_ping())
        kind, proto = verdict(_await_answer(dev, timeout_s, clock), pad)
        return Probe(pad=pad, kind=kind, proto=proto)
    except Exception as exc:  # noqa: BLE001 - any failure: we could not ask
        return Probe(pad=pad, kind=UNREACHABLE, proto=None, error=str(exc))
    finally:
        if dev is not None:
            try:
                dev.close()
            except Exception:  # noqa: BLE001
                pass


def send_boot(path: Any, hid: Any = None) -> str:
    """Send 0x7C 'BOOT'. A write error after a good open means the pad already
    detached into its flashing mode, which is success."""
    dev = None
    try:
        dev = _hid(hid).device()
        try:
            dev.open_path(path)
        except Exception:  # noqa: BLE001
            return BOOT_UNREACHABLE
        try:
            dev.write(pack_boot())
        except Exception:  # noqa: BLE001
            return BOOT_DETACHED
        return BOOT_SENT
    except Exception:  # noqa: BLE001 - no HID module at all
        return BOOT_UNREACHABLE
    finally:
        if dev is not None:
            try:
                dev.close()
            except Exception:  # noqa: BLE001
                pass


def boot_ok(result: str) -> bool:
    return result in (BOOT_SENT, BOOT_DETACHED)
