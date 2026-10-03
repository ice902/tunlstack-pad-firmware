# Third-party notices

This repository's own files are licensed under the GNU General Public License,
version 3 (GPL-3.0). The full text is in [`LICENSE`](LICENSE).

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
- Version: `<pinned in Task 22>`
- Licence: Python Software Foundation License Version 2 (PSF-2.0). The licences of
  the libraries Python itself ships with are listed at
  https://docs.python.org/3/license.html

### Tcl/Tk (through Python's tkinter)

- What: the toolkit that draws the flasher's window.
- Upstream: https://www.tcl.tk
- Version: `<pinned in Task 22>`
- Licence: the Tcl/Tk license (BSD-style).

### PyInstaller

- What: freezes the Python program into one `.exe`.
- Upstream: https://pyinstaller.org (source: https://github.com/pyinstaller/pyinstaller)
- Version: `<pinned in Task 22>`
- Licence: GPL-2.0-or-later with the PyInstaller Bootloader Exception for the
  bootloader and loader files embedded in the program (the exception allows
  distributing the frozen program on its own terms). The run-time hooks embedded in
  the program are Apache-2.0.

### dfu-util

- What: writes the KB16 firmware while the pad is in flashing mode.
- Upstream: https://dfu-util.sourceforge.net
- Version: `<pinned in Task 22>`
- SHA-256 of the bundled program: `<pinned in Task 22>`
- Licence: GPL-2.0-or-later.

### libusb

- What: the USB library dfu-util uses.
- Upstream: https://libusb.info (source: https://github.com/libusb/libusb)
- Version: `<pinned in Task 22>`
- Licence: LGPL-2.1-or-later.

### qmk_driver_installer

- What: installs the USB driver for the KB16's flashing mode (the one administrator
  prompt). The flasher gives it a driver list holding only the KB16 bootloader
  (`1EAF:0003`).
- Upstream: https://github.com/qmk/qmk_driver_installer
- Version: `<pinned in Task 22>`
- SHA-256 of the bundled program: `<pinned in Task 22>`
- Licence: GPL-3.0.

### libwdi

- What: the Windows driver-installation library inside `qmk_driver_installer`.
- Upstream: https://github.com/pbatard/libwdi
- Version: `<pinned in Task 22>`
- Licence: LGPL-3.0.

## Not included

- The original DOIO KB16 firmware is never stored in this repository or attached to
  a release. When you ask the flasher to restore a KB16, it downloads DOIO's own
  published file and checks its SHA-256 before writing it.
- YMDK publishes no original CV11 firmware. The flasher restores a CV11 only from the
  backup it made on your own PC before the first flash.
