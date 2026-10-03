"""Download the two programs the flasher carries, and their source code, from
their official release pages. Anything whose SHA-256 differs from the pin below
is refused: nothing is written and the script exits 1.

    python flasher/vendor/fetch_vendor.py           # fetch what is missing
    python flasher/vendor/fetch_vendor.py --check   # only verify what is there

Writes (both folders are git-ignored):
    vendor/bin/   dfu-util.exe, libusb-1.0.dll        (from the dfu-util 0.11
                                                        Windows binaries, win64)
                  qmk_driver_installer.exe            (qmk_driver_installer v1.01)
    vendor/src/   the source code of all three, at the exact versions bundled:
                  dfu-util-0.11.tar.gz, the libusb commit dfu-util 0.11's
                  Windows build used, qmk_driver_installer-1.01.tar.gz (which
                  carries libwdi 1.2.5 and the driver packages it installs)

The pins are also listed in NOTICE.md; tests/test_vendor.py keeps the two in
step. To move to a new upstream version: change a pin here and in NOTICE.md,
run this script, and check the new files before committing.

Exit codes: 0 all present and verified, 1 a hash mismatch or (with --check) a
missing file, 3 a download failed (site unreachable).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import sys
import tarfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent

DFU_UTIL_VERSION = "0.11"
#: libusb as built into dfu-util 0.11's Windows binaries: their README-bin.txt
#: says "latest git 2021-09-05 (pre-1.0.25) commit v1.0.24-66-g1a90627", and the
#: DLL's version resource reads 1.0.24.11650.
LIBUSB_COMMIT = "1a906274a66dd58bf81836db1306902d4a7dc185"
QMK_DRIVER_INSTALLER_VERSION = "1.01"
LIBWDI_VERSION = "1.2.5"            # configure.ac of qmk_driver_installer v1.01

USER_AGENT = "tunlpadflash-fetch-vendor/1"
TIMEOUT_S = 60
TRIES = 3


@dataclass(frozen=True)
class Member:
    """One file taken out of a downloaded archive."""
    path: str                       # path inside the archive
    name: str                       # file name in vendor/bin
    sha256: str


@dataclass(frozen=True)
class Download:
    name: str                       # file name it is saved under
    url: str
    sha256: str
    folder: str                     # "bin" or "src": where the file itself is kept;
                                    # "" when only its members are kept
    members: Tuple[Member, ...] = field(default_factory=tuple)


DOWNLOADS: Tuple[Download, ...] = (
    Download(
        name="dfu-util-0.11-binaries.tar.xz",
        url="https://dfu-util.sourceforge.net/releases/dfu-util-0.11-binaries.tar.xz",
        sha256="6450de30a7dcd8d8c1273f43f0b153f054fd24d85f7f38296b1ad8edbd2ddb25",
        folder="",
        members=(
            Member("dfu-util-0.11-binaries/win64/dfu-util.exe", "dfu-util.exe",
                   "4c3242657d492bff4220ce412dbf55de1564bc3cb1508f0bb2ffd4decb47ffb7"),
            Member("dfu-util-0.11-binaries/win64/libusb-1.0.dll", "libusb-1.0.dll",
                   "3c3c1f47c8040d841a940218874bcf88a47e24f58a115a6baff0869d2532fb8e"),
        ),
    ),
    Download(
        name="qmk_driver_installer.exe",
        url="https://github.com/qmk/qmk_driver_installer/releases/download/v1.01/"
            "qmk_driver_installer.exe",
        sha256="ccd78a40e3db74a189f42e3eab93463ef6c214c4f928b586992d70863b094431",
        folder="bin",
    ),
    Download(
        name="dfu-util-0.11.tar.gz",
        url="https://dfu-util.sourceforge.net/releases/dfu-util-0.11.tar.gz",
        sha256="b4b53ba21a82ef7e3d4c47df2952adf5fa494f499b6b0b57c58c5d04ae8ff19e",
        folder="src",
    ),
    Download(
        name="libusb-%s.tar.gz" % LIBUSB_COMMIT,
        url="https://github.com/libusb/libusb/archive/%s.tar.gz" % LIBUSB_COMMIT,
        sha256="9c95417c6dfafa883798fa8f6a0f726581573952c2293fa7b6c4252f38afbc37",
        folder="src",
    ),
    Download(
        name="qmk_driver_installer-1.01.tar.gz",
        url="https://github.com/qmk/qmk_driver_installer/archive/refs/tags/v1.01.tar.gz",
        sha256="7c53c5e5248cc8416ed0a74c6a66a1b1ad471810b8509c8023dd85e0930d24e3",
        folder="src",
    ),
)


class Refused(Exception):
    """A file's SHA-256 is not the pinned one."""


class Unreachable(Exception):
    """A download failed."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> Optional[str]:
    try:
        with open(path, "rb") as fh:
            return sha256_bytes(fh.read())
    except OSError:
        return None


def fetch(url: str) -> bytes:
    """GET ``url`` (following redirects), a few tries."""
    last = None
    for attempt in range(1, TRIES + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                return resp.read()
        except (urllib.error.URLError, OSError) as exc:
            last = exc
            if attempt < TRIES:
                time.sleep(2.0 * attempt)
    raise Unreachable("%s: %s" % (url, last))


def check(data: bytes, want: str, what: str) -> None:
    got = sha256_bytes(data)
    if got != want:
        raise Refused("%s: SHA-256 is %s, the pin is %s" % (what, got, want))


def member_bytes(archive: bytes, path: str) -> bytes:
    """One regular file out of a tar archive, read in memory (never extracted
    to disk by its own name)."""
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:*") as tar:
        info = tar.getmember(path)
        if not info.isfile():
            raise Refused("%s is not a regular file in the archive" % path)
        fh = tar.extractfile(info)
        if fh is None:
            raise Refused("%s can't be read from the archive" % path)
        return fh.read()


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    with open(part, "wb") as fh:
        fh.write(data)
    os.replace(part, path)


def targets(dl: Download, bin_dir: Path, src_dir: Path) -> List[Tuple[Path, str]]:
    """(file this download leaves on disk, its pinned SHA-256)."""
    if dl.members:
        return [(bin_dir / m.name, m.sha256) for m in dl.members]
    folder = bin_dir if dl.folder == "bin" else src_dir
    return [(folder / dl.name, dl.sha256)]


def run(bin_dir: Path, src_dir: Path, verify_only: bool = False,
        get: Callable[[str], bytes] = fetch, out=None) -> int:
    out = out or sys.stdout
    status = 0
    for dl in DOWNLOADS:
        files = targets(dl, bin_dir, src_dir)
        present = {p: sha256_file(p) for p, _ in files}
        bad = [(p, want, present[p]) for p, want in files if present[p] != want]
        if not bad:
            for p, want in files:
                out.write("ok      %s  %s\n" % (want, p.name))
            continue
        if verify_only:
            for p, want, got in bad:
                out.write("%s %s  (pin %s)\n" % ("MISSING" if got is None else "WRONG  ",
                                                p.name, want))
            status = 1
            continue
        try:
            data = get(dl.url)
            check(data, dl.sha256, dl.url)
            payloads: Dict[Path, bytes] = {}
            if dl.members:
                for m in dl.members:
                    blob = member_bytes(data, m.path)
                    check(blob, m.sha256, "%s in %s" % (m.path, dl.name))
                    payloads[bin_dir / m.name] = blob
            else:
                payloads[files[0][0]] = data
        except Refused as exc:
            out.write("REFUSED %s\n        nothing written for this file\n" % exc)
            status = 1
            continue
        except Unreachable as exc:
            out.write("UNREACHABLE %s\n" % exc)
            status = 3 if status == 0 else status
            continue
        for path, blob in payloads.items():
            write_atomic(path, blob)
            out.write("fetched %s  %s\n" % (sha256_bytes(blob), path.name))
    return status


def main(argv: Optional[List[str]] = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description="Fetch the flasher's bundled programs and their "
                                             "source code, pinned by SHA-256.")
    ap.add_argument("--check", action="store_true", help="verify only; download nothing")
    ap.add_argument("--bin-dir", default=str(HERE / "bin"))
    ap.add_argument("--src-dir", default=str(HERE / "src"))
    args = ap.parse_args(argv)
    return run(Path(args.bin_dir), Path(args.src_dir), verify_only=args.check)


if __name__ == "__main__":
    sys.exit(main())
