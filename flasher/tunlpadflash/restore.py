"""Where "Restore original" gets the original firmware from.

KB16  DOIO publishes its images. The backup note says which one the pad had;
      with no note (another PC, a reinstall, a pad flashed some other way) it is
      DOIO's ``kb16-01_v2.bin``, the image of the one supported stock KB16
      (D010:1601). The file is downloaded from DOIO's firmware page and used
      only if its SHA-256 equals the hash pinned here. It is never re-hosted.
      The download is kept only while the flow that uses it runs (it is
      ``temporary``: the controller has it deleted when the flow is over).
CV11  YMDK publishes none, so the source is the user's own backup (newest
      ``cv11-original-*.uf2`` whose .sha256 still matches, in the backups
      folder or the Documents folder earlier builds saved to: backup.py).
--from  (command line only) any image file the user names, after a type check.

Every refusal raises RestoreError with a message for the user; nothing is
written to the pad in any of those cases.
"""
from __future__ import annotations

import os
import urllib.request
import zlib
from dataclasses import dataclass
from typing import Callable, Optional

from . import bundle

DOIO_BASE_URL = "https://wiki.keebmonkey.com/doiofirmware/"

#: stock id -> (DOIO's file name, pinned SHA-256). The ids are backup.KB16_STOCK_IDS.
KB16_STOCK = {
    "D010:1601": ("kb16-01_v2.bin",
                  "0d1f21580b81d88f0e9e4a1bb87ae5a7a96f72677d12864651b6a0624cccac01"),
}
#: The stock id restored when no backup note names one: the only supported
#: stock KB16 (QMK's placeholder FEED:6060 is never taken for one, devices.py).
KB16_DEFAULT_STOCK = "D010:1601"

MAX_IMAGE_BYTES = 1024 * 1024
DOWNLOAD_TIMEOUT_S = 30
UF2_MAGIC = b"UF2\n"
_EXTENSIONS = {"kb16": ".bin", "cv11": ".uf2"}

NOTHING_WRITTEN = "Nothing was written to your pad."


class RestoreError(Exception):
    def __init__(self, message: str, retry: bool = False) -> None:
        super().__init__(message)
        self.retry = retry


@dataclass(frozen=True)
class RestoreImage:
    pad: str
    path: str
    sha256: str
    source: str
    temporary: bool = False          # a download: deleted once the flow is over


def fetch(url: str, timeout: float = DOWNLOAD_TIMEOUT_S) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "TUNLstack-Pad-Flasher"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read(MAX_IMAGE_BYTES + 1)
        encoding = (resp.headers.get("Content-Encoding") or "").strip().lower()
    if len(data) > MAX_IMAGE_BYTES:
        raise OSError("the download is larger than any KB16 firmware")
    if encoding in ("gzip", "x-gzip"):
        # Some servers send the file gzip-compressed whatever the request asks
        # for; the pinned hash is of the unpacked file. Any other encoding is
        # left as it came, and the pin check refuses it.
        data = _gunzip_bounded(data)
    return data


def _gunzip_bounded(data: bytes) -> bytes:
    unpacker = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        out = unpacker.decompress(data, MAX_IMAGE_BYTES + 1)
    except zlib.error as exc:
        raise OSError("the download is not valid gzip") from exc
    if len(out) > MAX_IMAGE_BYTES:
        raise OSError("the download is larger than any KB16 firmware")
    if not unpacker.eof:
        raise OSError("the download is cut short")
    return out


def kb16_image(store, workdir: str,
               fetcher: Callable[[str], bytes] = fetch) -> RestoreImage:
    stock = store.kb16_stock_id() or KB16_DEFAULT_STOCK
    name, pinned = KB16_STOCK[stock]
    try:
        data = fetcher(DOIO_BASE_URL + name)
    except Exception:  # noqa: BLE001 - any network failure reads the same to the user
        raise RestoreError(
            "Couldn't download DOIO's original firmware. Check your internet connection "
            "and click Retry. " + NOTHING_WRITTEN, retry=True) from None
    digest = bundle.sha256_bytes(data)
    if digest != pinned:
        raise RestoreError(
            "The downloaded file doesn't match DOIO's original KB16 firmware, so it "
            "wasn't used. " + NOTHING_WRITTEN)
    os.makedirs(workdir, exist_ok=True)
    path = os.path.join(workdir, name)
    with open(path, "wb") as fh:
        fh.write(data)
    return RestoreImage(pad="kb16", path=path, sha256=digest, source="DOIO " + name,
                        temporary=True)


def cv11_image(store) -> RestoreImage:
    path: Optional[str] = store.newest_cv11_backup()
    if path is None:
        folders = [str(f) for f in getattr(store, "folders", ())]
        where = (" The flasher looked in %s." % " and in ".join(folders)) if folders else ""
        raise RestoreError(
            "There's no backup of this CV11's original firmware on this PC (or it was "
            "changed since it was saved), so it can't be restored." + where + " "
            + NOTHING_WRITTEN)
    return RestoreImage(pad="cv11", path=path, sha256=bundle.sha256_file(path),
                        source=os.path.basename(path))


def file_image(pad: str, path: str) -> RestoreImage:
    """A user-named image (command line only)."""
    ext = _EXTENSIONS[pad]
    if not path.lower().endswith(ext):
        raise RestoreError("A %s image must be a %s file. %s"
                           % (pad.upper(), ext, NOTHING_WRITTEN))
    try:
        with open(path, "rb") as fh:
            data = fh.read(MAX_IMAGE_BYTES + 1)
    except OSError as exc:
        raise RestoreError("Couldn't read %s: %s. %s" % (path, exc, NOTHING_WRITTEN)) from None
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise RestoreError("%s doesn't look like pad firmware. %s" % (path, NOTHING_WRITTEN))
    if pad == "cv11" and not data.startswith(UF2_MAGIC):
        raise RestoreError("%s isn't a UF2 file. %s" % (path, NOTHING_WRITTEN))
    return RestoreImage(pad=pad, path=os.path.abspath(path),
                        sha256=bundle.sha256_bytes(data), source=os.path.abspath(path))
