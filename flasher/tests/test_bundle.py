"""bundle.py: firmware files are used only when SHA256SUMS.txt vouches for them."""
import hashlib

import pytest

from tunlpadflash import bundle


def _sums(folder, files):
    lines = []
    for name, data in files.items():
        (folder / name).write_bytes(data)
        lines.append("%s  %s" % (hashlib.sha256(data).hexdigest(), name))
    (folder / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_parse_sha256sums_both_styles():
    h = "a" * 64
    assert bundle.parse_sha256sums("%s  x.bin\n%s *build/out/y.uf2\njunk\n" % (h, h.upper())) == {
        "x.bin": h, "y.uf2": h}


def test_load_image_ok(tmp_path):
    _sums(tmp_path, {"tunlstack-kb16-1.0.0.bin": b"kb16", "tunlstack-cv11-1.0.0.uf2": b"cv11"})
    img = bundle.load_image("kb16", str(tmp_path))
    assert img.version == "1.0.0"
    assert img.sha256 == hashlib.sha256(b"kb16").hexdigest()
    assert img.path.endswith("tunlstack-kb16-1.0.0.bin")
    assert bundle.load_image("cv11", str(tmp_path)).pad == "cv11"


def test_load_image_refuses_a_damaged_file(tmp_path):
    _sums(tmp_path, {"tunlstack-kb16-1.0.0.bin": b"kb16"})
    (tmp_path / "tunlstack-kb16-1.0.0.bin").write_bytes(b"kb16 but changed")
    with pytest.raises(bundle.BundleError, match="damaged"):
        bundle.load_image("kb16", str(tmp_path))


def test_load_image_missing(tmp_path):
    with pytest.raises(bundle.BundleError, match="missing"):
        bundle.load_image("kb16", str(tmp_path))
    _sums(tmp_path, {"tunlstack-kb16-1.0.0.bin": b"kb16"})
    with pytest.raises(bundle.BundleError, match="CV11"):
        bundle.load_image("cv11", str(tmp_path))


def test_source_layout_defaults():
    assert bundle.vendor_dir().name == "vendor"
    assert bundle.firmware_dir().parts[-2:] == ("build", "out")
    assert bundle.drivers_txt().endswith("drivers.txt")


def test_programs_found_flat_or_in_bin(tmp_path):
    flat = tmp_path / "flat"
    flat.mkdir()
    (flat / "dfu-util.exe").write_bytes(b"MZ")
    (flat / "qmk_driver_installer.exe").write_bytes(b"MZ")
    assert bundle.dfu_util(str(flat)) == str(flat / "dfu-util.exe")
    assert bundle.driver_installer(str(flat)) == str(flat / "qmk_driver_installer.exe")
    src = tmp_path / "src"
    (src / "bin").mkdir(parents=True)
    (src / "bin" / "dfu-util.exe").write_bytes(b"MZ")
    (src / "bin" / "qmk_driver_installer.exe").write_bytes(b"MZ")
    assert bundle.dfu_util(str(src)) == str(src / "bin" / "dfu-util.exe")
    assert bundle.driver_installer(str(src)) == str(src / "bin" / "qmk_driver_installer.exe")
    assert bundle.drivers_txt(str(src)) == str(src / "drivers.txt")


def test_no_installer_anywhere(tmp_path):
    assert bundle.driver_installer(str(tmp_path)) is None


def test_assets_beside_vendor():
    assert bundle.assets_dir().parent == bundle.vendor_dir().parent
    assert (bundle.assets_dir() / "kb16-hold.png").is_file()
    assert (bundle.assets_dir() / "cv11-hold.png").is_file()
