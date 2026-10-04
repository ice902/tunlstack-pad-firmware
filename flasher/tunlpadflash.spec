# -*- mode: python ; coding: utf-8 -*-
# PyInstaller recipe for TUNLstack-Pad-Flasher.exe: one windowed program.
#
#   python flasher/vendor/fetch_vendor.py
#   python -m PyInstaller flasher/tunlpadflash.spec --noconfirm \
#       --distpath flasher/dist --workpath flasher/build
#
# Inside the program (bundle.py reads this layout):
#   vendor/    dfu-util.exe, libusb-1.0.dll, qmk_driver_installer.exe, drivers.txt
#   assets/    the key-hold pictures and the window icon
#   firmware/  tunlstack-kb16-<version>.bin, tunlstack-cv11-<version>.uf2,
#              SHA256SUMS.txt (from build/out, when the firmware has been built)
#
# Set TUNLPADFLASH_RELEASE=1 (the release workflow does) to refuse to build
# unless the programs AND both firmware files are present and every firmware
# file matches SHA256SUMS.txt. Without it, missing pieces are reported and the
# program is built anyway (a development build: it says it is incomplete when
# asked to flash).
#
# The programs are added as data. PyInstaller still recognises them as Windows
# programs and, following dfu-util.exe's imports, also collects a second copy of
# libusb-1.0.dll at the top level; that copy is dropped below (dfu-util loads the
# one beside it in vendor/). The files are stored unchanged (UPX stays off, no
# stripping): tests/test_vendor.py's pins are the bytes in the program.
import hashlib
import os
import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct,
                                                 StringTable, VarFileInfo, VarStruct,
                                                 VSVersionInfo)

HERE = Path(SPECPATH)                       # flasher/
REPO = HERE.parent
OUT = REPO / "build" / "out"
RELEASE = os.environ.get("TUNLPADFLASH_RELEASE") == "1"
PROGRAMS = ("dfu-util.exe", "libusb-1.0.dll", "qmk_driver_installer.exe")

problems = []
datas = []

for name in PROGRAMS:
    path = HERE / "vendor" / "bin" / name
    if path.is_file():
        datas.append((str(path), "vendor"))
    else:
        problems.append("vendor/bin/%s is missing (run flasher/vendor/fetch_vendor.py)" % name)
datas.append((str(HERE / "vendor" / "drivers.txt"), "vendor"))

# The elevated helper runs the installer (with drivers.txt) only when its copy
# matches bundle.PINNED: never ship files it would refuse.
PINNED = dict(re.findall(r'^\s+(DRIVER_INSTALLER|DRIVERS_TXT): "([0-9a-f]{64})",$',
                         (HERE / "tunlpadflash" / "bundle.py").read_text(encoding="utf-8"),
                         re.M))
for key, path in (("DRIVER_INSTALLER", HERE / "vendor" / "bin" / "qmk_driver_installer.exe"),
                  ("DRIVERS_TXT", HERE / "vendor" / "drivers.txt")):
    if key not in PINNED:
        problems.append("tunlpadflash/bundle.py has no PINNED %s" % key)
    elif path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() != PINNED[key]:
        problems.append("%s does not match bundle.PINNED" % path.name)

for pattern in ("*.png",):
    for path in sorted((HERE / "assets").glob(pattern)):
        datas.append((str(path), "assets"))

sums_path = OUT / "SHA256SUMS.txt"
firmware = sorted(OUT.glob("tunlstack-kb16-*.bin")) + sorted(OUT.glob("tunlstack-cv11-*.uf2"))
if sums_path.is_file():
    sums = {}
    for line in sums_path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([0-9A-Fa-f]{64}) [ *](.+)$", line.strip())
        if m:
            sums[os.path.basename(m.group(2).strip())] = m.group(1).lower()
    for path in firmware:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if sums.get(path.name) != digest:
            problems.append("build/out/%s does not match SHA256SUMS.txt" % path.name)
        datas.append((str(path), "firmware"))
    datas.append((str(sums_path), "firmware"))
for pad, pattern in (("KB16", "tunlstack-kb16-*.bin"), ("CV11", "tunlstack-cv11-*.uf2")):
    count = len(list(OUT.glob(pattern)))
    if count != 1:
        problems.append("build/out holds %d %s firmware files (%s), not 1" % (count, pad, pattern))
if not sums_path.is_file():
    problems.append("build/out/SHA256SUMS.txt is missing (the firmware hasn't been built)")

for problem in problems:
    print("tunlpadflash.spec: %s" % problem)
if problems and RELEASE:
    raise SystemExit("tunlpadflash.spec: refusing a release build: %d problem(s) above"
                     % len(problems))

version = re.search(r'__version__\s*=\s*"([^"]+)"',
                    (HERE / "tunlpadflash" / "__init__.py").read_text(encoding="utf-8")).group(1)
numbers = tuple(int(n) for n in re.findall(r"\d+", version)[:3]) + (0,)
numbers = (numbers + (0, 0, 0, 0))[:4]

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, mask=0x3F, flags=0x0, OS=0x40004,
                      fileType=0x1, subtype=0x0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", "TUNLstack Pad Flasher"),
            StringStruct("FileVersion", version),
            StringStruct("InternalName", "TUNLstack-Pad-Flasher"),
            StringStruct("LegalCopyright", "Free software under the GNU GPL version 3"),
            StringStruct("OriginalFilename", "TUNLstack-Pad-Flasher.exe"),
            StringStruct("ProductName", "TUNLstack Pad Flasher"),
            StringStruct("ProductVersion", version),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0409, 1200])]),
    ],
)

a = Analysis(
    [str(HERE / "flasher_main.py")],
    pathex=[str(HERE)],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["unittest", "pydoc", "pydoc_data", "doctest", "lib2to3", "test",
              "tkinter.test", "idlelib", "turtle", "turtledemo", "xmlrpc", "sqlite3",
              "multiprocessing", "asyncio", "concurrent"],
    noarchive=False,
    optimize=0,
)
# dfu-util.exe's own libusb lives in vendor/; no top-level duplicate.
a.binaries = [entry for entry in a.binaries if entry[0].lower() != "libusb-1.0.dll"]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="TUNLstack-Pad-Flasher",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon=str(HERE / "assets" / "flasher.ico"),
    version=version_info,
)
