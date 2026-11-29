# TUNLstack pad firmware

Free firmware for two macro pads, the DOIO KB16 and the YMDK CV11, plus a Windows
program that puts it on your pad for you.

## What it does

With this firmware on your pad, TUNLstack 1.0.1 or later can light each key in the
colour of one of your chats while TUNLstack is running. Older versions of TUNLstack
do not light the keys.

The app does the work. The firmware only shows what TUNLstack tells it to show.
When TUNLstack is not running, the keys glow a dim, slowly breathing blue.

TUNLstack is a separate Windows app (https://tunlstack.com). It is not part of this
download.

After flashing, the pad has TUNLstack's fixed key layout, and VIA and Vial no
longer connect to it. To use VIA or Vial again, go back to the original firmware
(see below).

## Supported pads

- **DOIO KB16, rev2** (model KB16-01, the wired one).
- **YMDK CV11.**

Not supported:

- DOIO KB16 rev1 (an older version with a different chip).
- DOIO KB16B-02 (the wireless version).

The flasher checks which pad you have. If it is not one of the supported pads, it
stops before changing anything.

## Flash your pad in 4 steps

1. **Download** `TUNLstack-Pad-Flasher.exe` from the latest release:
   `https://github.com/ice902/tunlstack-pad-firmware/releases/latest`
2. **Plug in your pad and run the file.**
3. **If Windows shows "Windows protected your PC":** click **More info**, then
   **Run anyway**. Windows shows this because the flasher is not code-signed.
4. **Follow the window.** It tells you what to do at each step:
   - It asks you to unplug the pad, then plug it back in while holding one key.
     On the KB16, hold the **top-left key**. On the CV11, press and hold the
     **knob**. This puts the pad in flashing mode.
   - **KB16:** Windows asks for administrator permission once each time you flash.
     The first time on a PC it asks before writing, to install a USB driver for the
     KB16's flashing mode. Without it, the pad cannot receive new firmware. If you
     click No then, nothing on your pad changes, and you can try again. After the
     first time, it asks once the firmware is written. Either way, that permission
     also lets the flasher restart the pad by itself at the end, so you don't
     unplug it. If you click No, or the pad doesn't come back by itself, the window
     asks you to unplug the pad and plug it back in once.
   - **CV11:** at the end, it asks you to unplug the pad and plug it back in once.

When the window says "Done", the firmware is on. Your keys light up whenever
TUNLstack 1.0.1 or later is running. You do not need to change anything in
TUNLstack.

Before the first flash, the flasher saves what it needs to undo it, in
`%LOCALAPPDATA%\TUNLstack Pad Flasher\backups` (on most PCs,
`C:\Users\<your name>\AppData\Local\TUNLstack Pad Flasher\backups`). The "Done"
screen shows the folder.

- **CV11:** a copy of the firmware that was on the pad.
- **KB16:** a note of which original DOIO firmware was on the pad.

Keep that folder. You need it to restore a CV11. Earlier test builds of the
flasher saved to `Documents\TUNLstack pad backups`; the flasher still
reads backups there, and never changes or deletes them.

## Updating

When a newer release comes out, download it and run it the same way. If your pad
already has this firmware, the flasher can usually switch it to flashing mode by
itself, so you may not need to hold any key.

## Go back to the original firmware

Run the flasher and click **Restore original**.

- **KB16:** the flasher downloads DOIO's original firmware and checks its SHA-256
  fingerprint before writing it. This step needs an internet connection.
- **CV11:** the flasher writes back the copy it saved before your first flash, from
  its backups folder (above). YMDK does not publish the original firmware, so
  without that backup the flasher cannot restore a CV11.

After restoring, your pad works with VIA or Vial as it did before.

## If something goes wrong

- **The flasher does not find your pad.** Unplug the pad, wait a few seconds, and
  plug it back in. Use a USB port on the PC itself, not a hub. Try another port.
  Try another cable: some cables only charge and carry no data.
- **The pad does not go into flashing mode.** Unplug it again. Hold the key (KB16:
  top-left; CV11: press the knob) before you plug it in, and keep holding until the
  window moves on.
- **The flash stopped part-way** (the cable came out, or the PC went to sleep).
  Both pads keep their flashing mode underneath the firmware, so you can try again.
  Plug the pad back in and run the flasher. It sees the pad in flashing mode and
  offers to finish, or to restore the original. A KB16 whose new firmware was
  already written only needs to restart, so the flasher offers just **Finish**;
  once the pad works, **Restore original** is there as usual.
- **You clicked No on the administrator prompt.** If Windows asked before the
  firmware was written (a KB16's first flash on a PC), nothing changed: run the
  flasher again and click Yes. If it asked after, the firmware is on: unplug the
  pad and plug it back in once, as the window says.
- **Your security software warns about the USB driver.** The driver installer
  creates its own certificate on your PC to install the driver. Some security
  software flags this.
- **The keys do not light up.** Make sure TUNLstack 1.0.1 or later is running.
  TUNLstack shows its version on Settings ▸ About. Unplug the pad and plug it back
  in once.
- **Asking for help.** The flasher keeps a short log of what it did, `flasher.log`,
  in `%LOCALAPPDATA%\TUNLstack Pad Flasher`. It holds no file paths and no user
  name. Attach it when you ask for help.

## Build it yourself

GPLv3 gives you the right to build this firmware yourself, change it, and install
your own version on your pad. Everything you need is published here.

**The source.** The firmware is this repository's `firmware/` folder (the KB16 and
CV11 keymaps, the CV11 board files, and `tunl_protocol.h`), built on top of QMK at
one fixed commit:

- QMK commit `96c3e85e59b1acfa0d43c32a224ba2b26123fe3d`, recorded in
  `build/qmk-pin.env`, with QMK's submodules at the commits QMK records
  (`git submodule update --init --recursive`).
- Build container:
  `ghcr.io/qmk/qmk_cli@sha256:b7d7fa8fb4432b569931de5ad59098cb788f440ed61a62c5126746b71aee0f4a`

**The build.** Run `build/build.sh` inside that container, from a copy of this
repository. With Docker:

```
docker run --rm -v "$PWD:/src" -w /src \
  ghcr.io/qmk/qmk_cli@sha256:b7d7fa8fb4432b569931de5ad59098cb788f440ed61a62c5126746b71aee0f4a \
  bash build/build.sh
```

It fetches QMK at the pinned commit (into `build/qmk_firmware`), adds this
repository's files, builds both firmware files into `build/out/`, and writes
`build/out/SHA256SUMS.txt`. The build is reproducible: your `SHA256SUMS.txt`
matches the one attached to the release. Before writing it, the build checks
that the CV11 firmware still has both ways into the pad's flashing mode (the CV11
has no boot button), and stops if either is gone.

Each release also attaches a complete source archive,
`tunlstack-pad-firmware-<version>-source.tar.gz`: QMK at the pin with all its
submodules and this repository's firmware already in place, plus this repository.
It builds the same files with no internet connection, in the same container:

```
tar xzf tunlstack-pad-firmware-<version>-source.tar.gz
cd tunlstack-pad-firmware-<version>
bash build/build.sh --offline qmk_firmware
```

Set `VERSION=<version>` to name the output files as the release does (the default
is `dev`). The release also attaches the source code of the two programs the
flasher carries and of the libusb library dfu-util uses. See
[`NOTICE.md`](NOTICE.md).

**The flasher.** Its source is `flasher/` (Python 3.11, standard library only).
`python flasher/vendor/fetch_vendor.py` downloads the two programs it carries
(dfu-util and `qmk_driver_installer`), the libusb library dfu-util uses, and their
source code from their official release pages, refusing any file whose SHA-256
differs from the pins in [`NOTICE.md`](NOTICE.md). `python -m PyInstaller flasher/tunlpadflash.spec` then
builds `TUNLstack-Pad-Flasher.exe`, with the firmware files from `build/out/`
inside. From a checkout, `python -m tunlpadflash` (run in `flasher/`) opens the
same window, and `python -m tunlpadflash --list` lists your pads from the command
line. The program takes the same arguments (`TUNLstack-Pad-Flasher.exe --list`);
started that way without a terminal, it writes its output to
`last-command-output.txt` in `%LOCALAPPDATA%\TUNLstack Pad Flasher`.

**Installing your own build.** Neither pad's flashing mode checks for a signature,
so it accepts firmware you build yourself.

- **KB16:** hold the top-left key while plugging in the pad, then write your file
  with `dfu-util -a 2 -d 1EAF:0003 -D <your-file>.bin -R`. This needs the USB driver
  for the KB16's flashing mode (the flasher installs it the first time it runs).
  On Windows the pad then stays in flashing mode until you unplug it and plug it
  back in: with that driver, `-R` can't restart it.
- **CV11:** press and hold the knob while plugging in the pad. A drive named
  `MT.KEY` appears. Copy your `.uf2` file onto it.

## Licence

This repository's own files are Copyright 2026 aioLABS Limited. Parts written by
others keep their own copyright notices, in the files' headers and in
[`NOTICE.md`](NOTICE.md).

GPL-3.0. See [`LICENSE`](LICENSE). Third-party parts and their licences, including
the BSD-2-Clause notice for the CV11 board files (Copyright (c) 2026 Assaf Gordon),
are in [`NOTICE.md`](NOTICE.md).

This project is not made by, or affiliated with, DOIO or YMDK.

**No warranty.** This firmware and the flasher come with no warranty, to the extent
the law allows (GPLv3 sections 15 and 16): you flash your pad at your own risk.
