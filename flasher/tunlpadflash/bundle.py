"""Files that travel with the flasher.

Frozen (the release program), everything sits under PyInstaller's unpack
folder:
    firmware/   tunlstack-kb16-<version>.bin, tunlstack-cv11-<version>.uf2,
                SHA256SUMS.txt
    vendor/     dfu-util.exe (+ its DLL), qmk_driver_installer.exe, drivers.txt

From source, ``vendor/`` is flasher/vendor (drivers.txt) with the two programs
in flasher/vendor/bin (downloaded by flasher/vendor/fetch_vendor.py), and the
firmware folder is the build output, build/out. Both can be overridden (the
CLI's --firmware-dir and --vendor-dir); a program is looked for in the vendor
folder itself first, then in its bin/ subfolder.

``assets/`` (the key-hold pictures) sits beside ``vendor/`` in both layouts.

A firmware file is used only when its SHA-256 equals the one SHA256SUMS.txt
lists for it. The files the elevated helper runs, or hands to what it runs, are
pinned here too (``PINNED``: the same pins as vendor/fetch_vendor.py and the
drivers.txt in vendor/; tests/test_vendor.py keeps them in step).
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Optional

SUMS_FILE = "SHA256SUMS.txt"
DRIVER_INSTALLER = "qmk_driver_installer.exe"
DRIVERS_TXT = "drivers.txt"

#: SHA-256 of the files the elevated helper copies to its administrators-only
#: folder before it runs them (adminhelper.py, admindir.py).
PINNED: Dict[str, str] = {
    DRIVER_INSTALLER: "ccd78a40e3db74a189f42e3eab93463ef6c214c4f928b586992d70863b094431",
    DRIVERS_TXT: "111dbe6fdc305c00bcb588885b50850d9288332ce5d59fbf60f0407992ed0f70",
}
_IMAGE_RE = {
    "kb16": re.compile(r"^tunlstack-kb16-(.+)\.bin$"),
    "cv11": re.compile(r"^tunlstack-cv11-(.+)\.uf2$"),
}


class BundleError(Exception):
    """A bundled file is missing or damaged. The message is for the user."""


@dataclass(frozen=True)
class Image:
    pad: str
    path: str
    sha256: str
    version: str


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False)) and hasattr(sys, "_MEIPASS")


def base_dir() -> Path:
    if frozen():
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent.parent          # flasher/


def vendor_dir(override: Optional[str] = None) -> Path:
    return Path(override) if override else base_dir() / "vendor"


def firmware_dir(override: Optional[str] = None) -> Path:
    if override:
        return Path(override)
    if frozen():
        return base_dir() / "firmware"
    return base_dir().parent / "build" / "out"


def assets_dir() -> Path:
    return base_dir() / "assets"


def _program(name: str, vendor: Optional[str]) -> Optional[str]:
    root = vendor_dir(vendor)
    for candidate in (root / name, root / "bin" / name):
        if candidate.is_file():
            return str(candidate)
    return None


def dfu_util(vendor: Optional[str] = None) -> Optional[str]:
    return _program("dfu-util.exe", vendor) or shutil.which("dfu-util")


def driver_installer(vendor: Optional[str] = None) -> Optional[str]:
    return _program(DRIVER_INSTALLER, vendor)


def drivers_txt(vendor: Optional[str] = None) -> str:
    return str(vendor_dir(vendor) / DRIVERS_TXT)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_sha256sums(text: str) -> Dict[str, str]:
    """{file name: lowercase hex} from `sha256sum` output ("<hex>  <name>" or
    "<hex> *<name>")."""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^([0-9A-Fa-f]{64}) [ *](.+)$", line.strip())
        if m:
            out[os.path.basename(m.group(2).strip())] = m.group(1).lower()
    return out


def load_image(pad: str, directory: Optional[str] = None) -> Image:
    """The bundled firmware for ``pad``, its hash checked against SHA256SUMS.txt."""
    folder = firmware_dir(directory)
    sums_path = folder / SUMS_FILE
    try:
        sums = parse_sha256sums(sums_path.read_text(encoding="utf-8"))
    except OSError:
        raise BundleError("This flasher is missing its firmware files. "
                          "Download the flasher again.") from None
    names = sorted(n for n in sums if _IMAGE_RE[pad].match(n))
    if len(names) != 1:
        raise BundleError("This flasher is missing its %s firmware file. "
                          "Download the flasher again." % pad.upper())
    name = names[0]
    path = folder / name
    try:
        actual = sha256_file(str(path))
    except OSError:
        raise BundleError("This flasher is missing its %s firmware file. "
                          "Download the flasher again." % pad.upper()) from None
    if actual != sums[name]:
        raise BundleError("This flasher's %s firmware file is damaged. "
                          "Download the flasher again." % pad.upper())
    return Image(pad=pad, path=str(path), sha256=actual,
                 version=_IMAGE_RE[pad].match(name).group(1))
