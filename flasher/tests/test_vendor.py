"""vendor/fetch_vendor.py: pinned downloads, refused on any SHA-256 mismatch;
and the release recipe (tunlpadflash.spec) carrying what the flasher needs."""
import hashlib
import importlib.util
import io
import re
import sys
import tarfile
from pathlib import Path

import pytest

FLASHER = Path(__file__).resolve().parents[1]
REPO = FLASHER.parent


def _load():
    spec = importlib.util.spec_from_file_location("fetch_vendor",
                                                  FLASHER / "vendor" / "fetch_vendor.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fetch_vendor"] = mod          # dataclasses look their module up
    spec.loader.exec_module(mod)
    return mod


fv = _load()
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _tar_xz(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@pytest.fixture
def fake_world(monkeypatch):
    """Pins rewritten to describe small fake files; returns (urls -> bytes)."""
    exe, dll = b"MZ dfu-util", b"MZ libusb"
    archive = _tar_xz({"pkg/win64/dfu-util.exe": exe, "pkg/win64/libusb-1.0.dll": dll})
    installer, source = b"MZ installer", b"source tarball"
    web = {"https://x/bin.tar.xz": archive, "https://x/inst.exe": installer,
           "https://x/src.tar.gz": source}
    downloads = (
        fv.Download("bin.tar.xz", "https://x/bin.tar.xz", _sha(archive), "",
                    (fv.Member("pkg/win64/dfu-util.exe", "dfu-util.exe", _sha(exe)),
                     fv.Member("pkg/win64/libusb-1.0.dll", "libusb-1.0.dll", _sha(dll)))),
        fv.Download("qmk_driver_installer.exe", "https://x/inst.exe", _sha(installer), "bin"),
        fv.Download("src.tar.gz", "https://x/src.tar.gz", _sha(source), "src"),
    )
    monkeypatch.setattr(fv, "DOWNLOADS", downloads)
    return web


def _run(tmp_path, web, verify_only=False):
    fetched = []

    def get(url):
        fetched.append(url)
        return web[url]
    out = io.StringIO()
    code = fv.run(tmp_path / "bin", tmp_path / "src", verify_only=verify_only, get=get, out=out)
    return code, fetched, out.getvalue()


def test_fetches_extracts_and_then_skips(tmp_path, fake_world):
    code, fetched, _ = _run(tmp_path, fake_world)
    assert code == 0 and len(fetched) == 3
    assert (tmp_path / "bin" / "dfu-util.exe").read_bytes() == b"MZ dfu-util"
    assert (tmp_path / "bin" / "libusb-1.0.dll").read_bytes() == b"MZ libusb"
    assert (tmp_path / "bin" / "qmk_driver_installer.exe").read_bytes() == b"MZ installer"
    assert (tmp_path / "src" / "src.tar.gz").read_bytes() == b"source tarball"
    assert not (tmp_path / "bin" / "bin.tar.xz").exists()          # only its members kept
    code, fetched, out = _run(tmp_path, fake_world)
    assert code == 0 and fetched == [] and out.count("ok ") == 4


def test_refuses_a_download_with_the_wrong_hash(tmp_path, fake_world):
    fake_world["https://x/inst.exe"] = b"MZ something else"
    code, _, out = _run(tmp_path, fake_world)
    assert code == 1 and "REFUSED" in out
    assert not (tmp_path / "bin" / "qmk_driver_installer.exe").exists()
    assert not list((tmp_path / "bin").glob("*.part"))
    assert (tmp_path / "bin" / "dfu-util.exe").exists()             # the others still land


def test_refuses_an_archive_member_with_the_wrong_hash(tmp_path, fake_world, monkeypatch):
    dl = fv.DOWNLOADS[0]
    bad = fv.Member(dl.members[0].path, dl.members[0].name, "0" * 64)
    monkeypatch.setattr(fv, "DOWNLOADS", (fv.Download(dl.name, dl.url, dl.sha256, "",
                                                      (bad, dl.members[1])),))
    code, _, out = _run(tmp_path, fake_world)
    assert code == 1 and "REFUSED" in out
    assert not (tmp_path / "bin" / "dfu-util.exe").exists()
    assert not (tmp_path / "bin" / "libusb-1.0.dll").exists()      # all or nothing


def test_check_mode_downloads_nothing(tmp_path, fake_world):
    code, fetched, out = _run(tmp_path, fake_world, verify_only=True)
    assert code == 1 and fetched == [] and "MISSING" in out


def test_unreachable_is_its_own_exit_code(tmp_path, fake_world):
    def get(url):
        raise fv.Unreachable(url)
    code = fv.run(tmp_path / "bin", tmp_path / "src", get=get, out=io.StringIO())
    assert code == 3


# -- the real pins ----------------------------------------------------------------

def test_pins_are_official_https_and_well_formed():
    hosts = ("https://dfu-util.sourceforge.net/releases/",
             "https://github.com/qmk/qmk_driver_installer/",
             "https://github.com/libusb/libusb/")
    for dl in fv.DOWNLOADS:
        assert dl.url.startswith(hosts), dl.url
        assert HEX64.match(dl.sha256), dl.name
        for m in dl.members:
            assert HEX64.match(m.sha256), m.name
    names = {m.name for dl in fv.DOWNLOADS for m in dl.members} | \
        {dl.name for dl in fv.DOWNLOADS if dl.folder == "bin"}
    assert names == {"dfu-util.exe", "libusb-1.0.dll", "qmk_driver_installer.exe"}


def test_notice_lists_every_pin():
    notice = (REPO / "NOTICE.md").read_text(encoding="utf-8")
    assert "<pinned in Task" not in notice
    for dl in fv.DOWNLOADS:
        assert dl.url in notice, dl.url
        assert dl.sha256 in notice, dl.name
        for m in dl.members:
            assert m.sha256 in notice, m.name
    assert fv.LIBUSB_COMMIT in notice and fv.LIBWDI_VERSION in notice


# -- the release recipe ----------------------------------------------------------

def test_spec_bundles_programs_driver_list_assets_and_firmware():
    spec = (FLASHER / "tunlpadflash.spec").read_text(encoding="utf-8")
    for needed in ("dfu-util.exe", "libusb-1.0.dll", "qmk_driver_installer.exe",
                   "drivers.txt", "assets", "SHA256SUMS.txt", "tunlstack-kb16-",
                   "tunlstack-cv11-", "TUNLstack-Pad-Flasher", "console=False", "upx=False"):
        assert needed in spec, needed


def test_generated_folders_are_ignored():
    ignored = (REPO / ".gitignore").read_text(encoding="utf-8").splitlines()
    for line in ("flasher/vendor/bin/", "flasher/vendor/src/", "flasher/build/"):
        assert line in ignored, line


# -- the pins the elevated helper checks its copies against -------------------------

def test_bundle_pins_match_fetch_vendor_and_the_drivers_list():
    from tunlpadflash import bundle
    pinned = {dl.name: dl.sha256 for dl in fv.DOWNLOADS if dl.folder == "bin"}
    assert bundle.PINNED["qmk_driver_installer.exe"] == pinned["qmk_driver_installer.exe"]
    drivers = (FLASHER / "vendor" / "drivers.txt").read_bytes()
    assert bundle.PINNED["drivers.txt"] == _sha(drivers)


def test_release_build_refuses_files_the_helper_would_refuse():
    spec = (FLASHER / "tunlpadflash.spec").read_text(encoding="utf-8")
    assert "PINNED" in spec
