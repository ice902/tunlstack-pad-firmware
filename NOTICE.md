# Third-party notices

This repository's own files are Copyright 2026 aioLABS Limited.

They are licensed under the GNU General Public License, version 3 (GPL-3.0), except
where a file's header names another licence: some files are GPL version 2 or later,
and the company's changes to the CV11 board files are BSD-2-Clause, like the files
they change. The full text of GPL-3.0 is in [`LICENSE`](LICENSE).

Each release publishes a flasher program and two firmware files. They are built
from this repository together with the third-party software listed below. For each
item: what it is, where it comes from, which version is used, and its licence.

## In the firmware files (DOIO KB16 and YMDK CV11)

Both pads use ARM chips, and the firmware includes ChibiOS/RT, which is licensed
GPL-3.0-only. The compiled firmware files are therefore distributed under GPL-3.0.
Their complete corresponding source is this repository plus QMK at the commit pinned
in [`build/qmk-pin.env`](build/qmk-pin.env), with QMK's submodules. Each release also
attaches all of it as one source archive.

### QMK Firmware

- What: the keyboard firmware framework both firmware files are built on. The DOIO
  KB16 board definition (`keyboards/doio/kb16/rev2`) is QMK's own, used unchanged.
- Upstream: https://github.com/qmk/qmk_firmware
- Version: commit `96c3e85e59b1acfa0d43c32a224ba2b26123fe3d` (`0.33.13-8-g96c3e85e59`)
- Licence: GPL-2.0-or-later for most of QMK. Some files carry other compatible
  licences, stated in their headers.

### ChibiOS (QMK submodule `lib/chibios`)

- What: the real-time kernel and hardware layer the firmware runs on.
- Upstream: https://www.chibios.org (the build fetches QMK's copy,
  https://github.com/qmk/ChibiOS)
- Version: commit `6170ddf92d55be54c89b708d1882eea229edeb2c`
- Licence: ChibiOS/RT (the kernel) is GPL-3.0-only. ChibiOS/HAL (the hardware layer)
  is Apache-2.0 (https://www.apache.org/licenses/LICENSE-2.0).
  Copyright (C) 2006-2026 Giovanni Di Sirio.

### ChibiOS-Contrib (QMK submodule `lib/chibios-contrib`)

- What: community drivers and board support for ChibiOS.
- Upstream: https://github.com/qmk/ChibiOS-Contrib
- Version: commit `5a9ad82b6ba4f649cdb800e8c2bbc9be2d3ce767`
- Licence: Apache-2.0 for most files; some files are GPL-3.0. Each file's header
  states its licence.

### printf (QMK submodule `lib/printf`)

- What: the small text-formatting library QMK builds into ARM firmware.
- Upstream: https://github.com/qmk/printf
- Version: commit `c2e3b4e10d281e7f0f694d3ecbd9f320977288cc`
- Licence: MIT. Full text:

```
The MIT License (MIT)

Copyright (c) 2014 Marco Paland
Copyright (c) 2021 Eyal Rozenberg

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### YMDK CV11 board files (`firmware/cv11/`)

- What: the CV11 board definition (pins, LEDs, the knob, the bootloader jump).
  QMK has no CV11 board at the pinned commit, so these files are carried here.
- Upstream: https://github.com/agordon/qmk-vial-ymdk-cv11, commit
  `2ad5697d2543f2563de88219f66a09632d423c61` (its `src/qmk_firmware` variant)
- Licence: BSD-2-Clause. Our changes to these files, and why, are listed in
  `firmware/cv11/PROVENANCE.md`.
- Upstream declares the licence by an SPDX identifier on each file and ships no
  licence text of its own. The copyright line names the author of record for the
  commit above. The notice is reproduced in full here because clause 2 asks for it
  in the documentation of binary releases:

```
Copyright (c) 2026 Assaf Gordon

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```

## In the flasher (`TUNLstack-Pad-Flasher.exe`)

The flasher is written in Python and frozen into one Windows program with
PyInstaller. It also carries two separate programs, dfu-util and
`qmk_driver_installer`, which it runs as they are. The source code of both, at the
exact versions bundled, is attached to each release.

### Python (CPython)

- What: the language runtime frozen into the flasher, with the parts of the standard
  library the flasher uses.
- Upstream: https://www.python.org
- Version: `3.11.9` (64-bit, the python.org build)
- Licence: Python Software Foundation License Version 2 (PSF-2.0). The licences of
  the libraries Python itself ships with are listed at
  https://docs.python.org/3/license.html

### Tcl/Tk (through Python's tkinter)

- What: the toolkit that draws the flasher's window.
- Upstream: https://www.tcl.tk
- Version: `8.6.12` (the copy Python 3.11.9 ships with)
- Licence: the Tcl/Tk license (BSD-style).

### PyInstaller

- What: freezes the Python program into one `.exe`.
- Upstream: https://pyinstaller.org (source: https://github.com/pyinstaller/pyinstaller)
- Version: `6.19.0`
- Licence: GPL-2.0-or-later with the PyInstaller Bootloader Exception for the
  bootloader and loader files embedded in the program (the exception allows
  distributing the frozen program on its own terms). The run-time hooks embedded in
  the program are Apache-2.0.

### dfu-util

- What: writes the KB16 firmware while the pad is in flashing mode.
- Upstream: https://dfu-util.sourceforge.net
- Version: `0.11`, the project's own Windows build (64-bit `win64/dfu-util.exe`)
- Downloaded from:
  https://dfu-util.sourceforge.net/releases/dfu-util-0.11-binaries.tar.xz
  (SHA-256 `6450de30a7dcd8d8c1273f43f0b153f054fd24d85f7f38296b1ad8edbd2ddb25`)
- SHA-256 of the bundled program (`dfu-util.exe`):
  `4c3242657d492bff4220ce412dbf55de1564bc3cb1508f0bb2ffd4decb47ffb7`
- Source code: https://dfu-util.sourceforge.net/releases/dfu-util-0.11.tar.gz
  (SHA-256 `b4b53ba21a82ef7e3d4c47df2952adf5fa494f499b6b0b57c58c5d04ae8ff19e`)
- Licence: GPL-2.0-or-later.

### libusb

- What: the USB library dfu-util uses.
- Upstream: https://libusb.info (source: https://github.com/libusb/libusb)
- Version: the `libusb-1.0.dll` that comes with dfu-util 0.11's Windows build, built
  from libusb commit `1a906274a66dd58bf81836db1306902d4a7dc185`
  (`v1.0.24-66-g1a90627`, the commit that build's notes name; the DLL reports
  version 1.0.24.11650). It is a separate file next to `dfu-util.exe`, so it can be
  replaced.
- SHA-256 of the bundled `libusb-1.0.dll`:
  `3c3c1f47c8040d841a940218874bcf88a47e24f58a115a6baff0869d2532fb8e`
- Source code: https://github.com/libusb/libusb/archive/1a906274a66dd58bf81836db1306902d4a7dc185.tar.gz
  (SHA-256 `9c95417c6dfafa883798fa8f6a0f726581573952c2293fa7b6c4252f38afbc37`)
- Licence: LGPL-2.1-or-later.

### qmk_driver_installer

- What: installs the USB driver for the KB16's flashing mode (the one administrator
  prompt). The flasher gives it a driver list holding only the KB16 bootloader
  (`1EAF:0003`).
- Upstream: https://github.com/qmk/qmk_driver_installer
- Version: release `v1.01` (tag commit `8993377d672d66dcd18b2609ddce7cbca4f77352`)
- Downloaded from:
  https://github.com/qmk/qmk_driver_installer/releases/download/v1.01/qmk_driver_installer.exe
- SHA-256 of the bundled program (`qmk_driver_installer.exe`):
  `ccd78a40e3db74a189f42e3eab93463ef6c214c4f928b586992d70863b094431`
- Source code: https://github.com/qmk/qmk_driver_installer/archive/refs/tags/v1.01.tar.gz
  (SHA-256 `7c53c5e5248cc8416ed0a74c6a66a1b1ad471810b8509c8023dd85e0930d24e3`)
- Licence: the program's own source file (`qmk_installer/qmk_installer.c`) and
  libwdi are LGPL-3.0-or-later; the repository also carries the GPL-3.0 text
  (`COPYING`) that covers libwdi's sample programs. Both texts are in the source
  code above.

### libwdi

- What: the Windows driver-installation library inside `qmk_driver_installer`.
- Upstream: https://github.com/pbatard/libwdi
- Version: `1.2.5` (the copy inside qmk_driver_installer v1.01, per its `configure.ac`)
- Licence: LGPL-3.0-or-later.
- libwdi carries the driver packages it can install: WinUSB (with Microsoft's
  WinUSB and WDF co-installers, which Microsoft allows to be redistributed),
  libusb-win32 `1.2.6.0` and libusbK `3.0.7.0`. The flasher only ever asks for
  WinUSB. Their licence files are in the qmk_driver_installer source code above.

## Not included

- The original DOIO KB16 firmware is never stored in this repository or attached to
  a release. When you ask the flasher to restore a KB16, it downloads DOIO's own
  published file and checks its SHA-256 before writing it.
- YMDK publishes no original CV11 firmware. The flasher restores a CV11 only from the
  backup it made on your own PC before the first flash.
