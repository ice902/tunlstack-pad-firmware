"""ping.py: protocol constants pinned to the firmware header, the verdict kinds,
the PING probe and the BOOT command, all against a fake HID module."""
import re
from pathlib import Path

import pytest

from tunlpadflash import ping

HEADER = Path(__file__).resolve().parents[2] / "firmware" / "tunl_protocol.h"


def _header_defines():
    text = HEADER.read_text(encoding="utf-8")
    out = {}
    for name, value in re.findall(r"^#define\s+TUNL_(\w+)\s+(0x[0-9A-Fa-f]+)", text, re.M):
        out[name] = int(value, 16)
    return out


def test_protocol_constants_pinned_to_header():
    d = _header_defines()
    assert ping.REPORT_LEN == d["REPORT_LEN"] == 32
    assert ping.REPORT_ID == d["REPORT_ID"] == 0
    assert ping.CMD_PING == d["CMD_PING"] == 0x7E
    assert ping.CMD_BOOTLOADER == d["CMD_BOOTLOADER"] == 0x7C
    assert ping.EV_UNHANDLED == d["EV_UNHANDLED"] == 0xFF
    assert ping.BOOT_MAGIC == bytes(d["BOOT_MAGIC_%d" % i] for i in range(4)) == b"BOOT"
    assert ping.PING_MAGIC == bytes(d["PING_MAGIC_%d" % i] for i in range(4)) == b"TUNL"


def test_per_pad_protocol_versions():
    assert ping.PROTOCOL == {"kb16": 0x02, "cv11": 0x03}


def test_packed_writes_are_33_bytes_with_leading_report_id():
    p = ping.pack_ping()
    b = ping.pack_boot()
    assert len(p) == len(b) == 33
    assert p[0] == 0 and p[1] == 0x7E and p[2:] == bytes(31)
    assert b[0] == 0 and b[1] == 0x7C and b[2:6] == b"BOOT" and b[6:] == bytes(27)


def _reply(proto, magic=b"TUNL"):
    # A protocol-0x02 KB16 answers bytes 0-5 only; the rest is zero padding.
    return (bytes([0x7E]) + magic + bytes([proto])).ljust(32, b"\x00")


@pytest.mark.parametrize("pad,proto,kind", [
    ("kb16", 0x02, "tunl"),
    ("kb16", 0x01, "stale"),
    ("kb16", 0x03, "newer"),
    ("cv11", 0x03, "tunl"),
    ("cv11", 0x02, "stale"),
    ("cv11", 0x04, "newer"),
])
def test_verdict_kinds(pad, proto, kind):
    assert ping.verdict(_reply(proto), pad) == (kind, proto)


def test_verdict_stock_shapes():
    assert ping.verdict(None, "kb16") == ("stock", None)                     # silence
    assert ping.verdict(bytes([0xFF, 0x7E]).ljust(32, b"\0"), "kb16") == ("stock", None)
    assert ping.verdict(_reply(0x02, magic=b"VIAL"), "kb16") == ("stock", None)
    assert ping.verdict(b"", "cv11") == ("stock", None)


def test_kinds_match_the_engine():
    assert ping.KINDS == ("tunl", "stale", "newer", "stock")


# -- fake HID -----------------------------------------------------------------

class FakeDevice:
    def __init__(self, world):
        self.w = world
        self.closed = False

    def open_path(self, path):
        if self.w.open_error:
            raise OSError(5, "Access is denied")
        self.w.opened.append(path)

    def read(self, length, timeout_ms=0):
        if self.w.read_error:
            raise OSError(1167, "device not connected")
        if self.w.queue:
            return list(self.w.queue.pop(0))[:length]
        return []

    def write(self, buf):
        self.w.writes.append(bytes(buf))
        if self.w.write_error:
            raise OSError(1167, "The device is not connected")
        if bytes(buf)[1:2] == b"\x7E" and self.w.answer is not None:
            self.w.queue.extend(self.w.answer)
        return len(buf)

    def close(self):
        self.closed = True
        self.w.closed += 1


class FakeHid:
    def __init__(self, answer=None, stale=(), open_error=False, write_error=False,
                 read_error=False):
        self.answer = answer
        self.queue = list(stale)
        self.open_error = open_error
        self.write_error = write_error
        self.read_error = read_error
        self.opened, self.writes = [], []
        self.closed = 0

    def device(self):
        return FakeDevice(self)


def test_probe_tunl_after_draining_stale_input():
    stale_key = bytes([0x10, 3, 1]).ljust(32, b"\0")
    old_ping = _reply(0x01)                     # an earlier answer must not count
    hid = FakeHid(answer=[bytes([0x11, 0, 1]).ljust(32, b"\0"), _reply(0x02)],
                  stale=[stale_key, old_ping])
    r = ping.probe(b"\\\\?\\hid#kb16", "kb16", hid=hid, timeout_s=0.2)
    assert (r.kind, r.proto) == ("tunl", 0x02)
    assert hid.writes == [ping.pack_ping()]
    assert hid.closed == 1


def test_probe_unhandled_is_stock():
    hid = FakeHid(answer=[bytes([0xFF, 0x7E]).ljust(32, b"\0")])
    r = ping.probe(b"p", "cv11", hid=hid, timeout_s=0.2)
    assert (r.kind, r.proto) == ("stock", None)


def test_probe_silence_is_stock():
    r = ping.probe(b"p", "kb16", hid=FakeHid(answer=None), timeout_s=0.05)
    assert r.kind == "stock"


def test_probe_open_failure_is_unreachable_never_stock():
    hid = FakeHid(open_error=True)
    r = ping.probe(b"p", "kb16", hid=hid, timeout_s=0.05)
    assert r.kind == ping.UNREACHABLE
    assert "denied" in r.error


def test_probe_write_or_read_failure_is_unreachable():
    assert ping.probe(b"p", "kb16", hid=FakeHid(write_error=True),
                      timeout_s=0.05).kind == ping.UNREACHABLE
    hid = FakeHid(read_error=True)
    assert ping.probe(b"p", "kb16", hid=hid, timeout_s=0.05).kind == ping.UNREACHABLE
    assert hid.closed == 1


def test_send_boot_sent():
    hid = FakeHid()
    assert ping.send_boot(b"p", hid=hid) == ping.BOOT_SENT
    assert hid.writes == [ping.pack_boot()]
    assert hid.closed == 1


def test_send_boot_write_error_means_the_pad_detached():
    hid = FakeHid(write_error=True)
    assert ping.send_boot(b"p", hid=hid) == ping.BOOT_DETACHED
    assert ping.boot_ok(ping.BOOT_DETACHED) and ping.boot_ok(ping.BOOT_SENT)


def test_send_boot_open_failure_is_unreachable():
    hid = FakeHid(open_error=True)
    assert ping.send_boot(b"p", hid=hid) == ping.BOOT_UNREACHABLE
    assert not ping.boot_ok(ping.BOOT_UNREACHABLE)
    assert hid.writes == []
