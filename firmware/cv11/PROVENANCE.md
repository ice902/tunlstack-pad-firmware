# PROVENANCE: the YMDK CV11 board files

The CV11 board files in this directory are third-party source: a QMK port of the YMDK CV11
by Assaf Gordon, licensed BSD-2-Clause. This file records where they came from, every
change made to them, and the licence they carry. Read it before editing anything here, and
before assuming any byte here is ours.

`keymaps/tunl/` is not third-party. It is this project's own keymap, GPL-2.0-or-later (see
"Licences" below).

## Upstream

| | |
|---|---|
| Project | QMK/VIAL Firmware for YMDK CV11 keypads |
| URL | https://github.com/agordon/qmk-vial-ymdk-cv11 |
| Author | Assaf Gordon |
| Commit | `2ad5697d2543f2563de88219f66a09632d423c61` ("fix readme table layout", 2026-05-03) |
| Path | `src/qmk_firmware/keyboards/ymdk/cv11/` |
| Declared licence | `BSD-2-Clause`, as SPDX identifiers on each source file |

The upstream repository carries **two** variants of the board. The files here come from
**`src/qmk_firmware`**: plain QMK, `rgblight`, no Vial. They are **not** from
`src/vial-qmk`, the Vial fork. The one exception is a single table, listed under "Taken
from the Vial variant" below.

## Upstream file hashes

SHA-256 of every file in upstream's `src/qmk_firmware/keyboards/ymdk/cv11/` at the commit
above, as git stores them (LF line endings). To check one against upstream:
`git show 2ad5697d:src/qmk_firmware/keyboards/ymdk/cv11/<file> | sha256sum`

```
a07469414a38ddf56faaff79091895790fbaa3b146b24e1e8e5e558412020691  keyboard.json
0f81b418e35923cd6f8eec635a6ea2d199e9cfdda285dcce6a489e88268ef957  config.h
c2714aacab14ce51236a45c12cb6ea1f6355563a4423a9cfcf664d58dc425f1f  cv11.c
5ab06ac2f149cf0423cf2b2b3f451a5c8972dff8d75460a2f952ee7434bc154d  halconf.h
a97a4b20a08ce9204c35518282237bd1fa5f96c9e6ecb5609bbee1687dc9e642  mcuconf.h
fb010e9e67f72f9df60cd5b75203fe1216c11dec10a6fb34200ec1d532ff3e99  rules.mk
a3f845f44bb4fbb90cd62b2f559040b611d1c09c8ee52ff470ddbbac7217ca31  readme.md
2a1f60f843fe19234721fff5454e4bdd2c8049648106db14b824fc69331c9200  ld/STM32F103xB_dapboot.ld
3cecaa311fb397d5e9b2e78c7e4674a1e2c76d6b6a654191ddde4d9d4408eeee  keymaps/default/keymap.c
dc0931108c29e300e22c3b57045df94ae547e0326e0fe052d5bfab80d3fd4846  keymaps/midi/keymap.c
44007d6b3c167f66718dfcf8cc8277599ca07668090c69a10f19a0fe7307f2a5  keymaps/midi/config.h
```

`halconf.h`, `mcuconf.h`, `rules.mk`, `ld/STM32F103xB_dapboot.ld` and
`keymaps/default/keymap.c` are unchanged: their bytes here match the hashes above.
`keyboard.json`, `config.h` and `cv11.c` carry the edits listed below. `readme.md` and
`keymaps/midi/` are not included.

Where an upstream file carries a `SPDX-License-Identifier: BSD-2-Clause` header, the header
is kept unchanged.

## Our edits

Every change from upstream, with the reason. Everything not listed is byte-identical to the
hashes above.

| File | Edit | Why |
|---|---|---|
| `keyboard.json` | `rgblight` feature + block -> `rgb_matrix` feature + block (`driver: ws2812`, `led_count: 11`, `max_brightness: 255`, one animation `solid_color`) | `rgb_matrix_indicators_user()` is the per-render hook the keymap paints every key from; `rgblight` has no equivalent. `RGB_MATRIX_LED_COUNT` is also what the keymap's `_Static_assert` pins to `TUNL_LED_COUNT`. ONE animation, not the Vial variant's 43: those are what grow the image from 39,828 to 62,184 B. |
| `keyboard.json` | removed `"encoder_map": true` | With it on, `quantum/encoder.c` routes every detent through `encoder_map[]` via `action_exec()` and **never calls `encoder_update_user`**. It builds, flashes, and the knob does nothing. `"encoder": true` stays: that is `ENCODER_ENABLE`. |
| `keyboard.json` | removed `"via": true` | QMK's `via.c` defines `raw_hid_receive()` itself; the keymap's own handler would either fail to link or silently lose. |
| `keyboard.json` | removed `"midi": true` | Flash cost, and it pulls in the `cv11.c` `#error` guard below. |
| `keyboard.json` | removed `"console": true` | A 5 s heartbeat on the console, and flash cost. |
| `keyboard.json` | `"keyboard_name": "CV11-gordon"` -> `"CV11 TUNLstack"` (the USB product string); `usb.vid` / `usb.pid` `45D4:1102` **unchanged** | The inherited string named the community port, so this firmware could not be told apart from the community Vial build by its USB descriptors. The stock IDs are kept, as upstream QMK does; only the product string changes. The TUNLstack app still identifies this firmware by the `PING` reply (`'T','U','N','L'`), never by this string. |
| `config.h` | deleted the `MIDI_ADVANCED` comment + `#define` | Goes with the `midi` feature and its `#error` guard. |
| `config.h` | added a comment above `WEAR_LEVELING_EFL_FLASH_SIZE` | Records that the define is load-bearing and belongs to the board: restating it at keymap level moves the emulated-EEPROM store into the application on a DAPBoot-at-`0x08004000` layout. The define itself is unchanged. |
| `cv11.c` | deleted the `#if defined(MIDI_ENABLE) && defined(MIDI_ADVANCED) ... #error` guard | It makes dropping MIDI fail the **whole board build**, not just the midi keymap. |
| `cv11.c` | deleted `housekeeping_task_user()` | A *user*-level hook defined in a *keyboard*-level file. It collides at link with the keymap's own hook, and it prints a 5 s console heartbeat. |
| `cv11.c` | added a comment block above `bootloader_jump()` | `0x20004000` is unreserved: `.bss` ends at `0x200022d8`, and the DAPBoot magic word sits about 7.5 KB above it in the heap/stack region with nothing in the linker script reserving it. Also records that this is one of only two routes into the bootloader, and that the board has no reset button. `bootloader_jump()` itself is unchanged. |
| `cv11.c` | one non-ASCII em dash in the `"BOOT"` inline comment -> ASCII hyphen | Cosmetic. |
| `readme.md` | **not included** | An unedited QMK new-keyboard template: its flash command (`make cv11:default`) names the wrong path, and its Bootloader section describes a physical reset button this board does not have. |
| `keymaps/midi/` | **not included** | It needs the `MIDI_ADVANCED` defines this tree deletes. |
| `halconf.h`, `mcuconf.h`, `rules.mk`, `ld/STM32F103xB_dapboot.ld`, `keymaps/default/keymap.c` | **no edits** | Byte-identical to the hashes above. |

`keymaps/default/keymap.c` is kept unchanged on purpose: it has no MIDI, it is the
flash-size baseline, and it gives a control build to compare against.

**Why `max_brightness: 255`.** In QMK, `RGB_MATRIX_MAXIMUM_BRIGHTNESS` only clamps the
effect engine's HSV value (`quantum/rgb_matrix/rgb_matrix.c`, plus VIA's brightness
scaling, which is off here). Nothing clamps `rgb_matrix_set_color()`, which writes the
LED buffer directly, and that is the call the `tunl` keymap uses. So the cap does nothing
on this firmware, and 255 is declared so that it stays correct if that ever changes.

## Taken from the Vial variant

`keymaps/tunl/keymap.c` is this project's own code, except its `g_led_config` table. That
table comes from upstream's `src/vial-qmk/keyboards/ymdk/cv11/keymaps/vial/keymap.c`, lines
22-36 (BSD-2-Clause, same author, same commit), and the keymap marks it at the point of
use. Nothing else is taken from the Vial variant.

## Licences

- **The CV11 board files** (everything in this directory except `keymaps/tunl/`):
  BSD-2-Clause, full text below.
- **`keymaps/tunl/`**: this project's own keymap. `keymap.c` states GPL-2.0-or-later in
  its header; the other two files fall under the repository's GPL-3.0 (`LICENSE`). The
  `g_led_config` table above stays BSD-2-Clause.
- **The compiled firmware**: built on QMK (GPL-2.0-or-later) with ChibiOS/RT
  (GPL-3.0-only), so the `.uf2` is distributed under GPL-3.0, with its complete
  corresponding source in this repository. See `LICENSE` and `NOTICE.md` at the
  repository root.

### BSD-2-Clause, as it applies to the CV11 board files

Upstream declares `BSD-2-Clause` by SPDX identifier and ships no licence text and no
copyright line of its own. The text is reproduced here to meet clause 1 for this
redistribution of source, with the copyright attributed to the author of record for commit
`2ad5697d`.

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
