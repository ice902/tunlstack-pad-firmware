// Copyright 2026 The TUNLstack pad firmware authors
// SPDX-License-Identifier: GPL-2.0-or-later
//
// TUNLstack macropad — keymap-level overrides for the DOIO KB16 rev2.
// The pad is a live status surface driven by tools/macropad/padd.py, not a
// splash-screen novelty, so the two stock OLED behaviours both have to go.

#pragma once

// -- board geometry (was tunl_protocol.h; see that file's header for why) ----
//
// One shared header now serves two boards, and a single set-equality cross-pin
// can only ever describe one of them — so each keymap declares its own numbers
// and the shared header #errors if any of them is missing. Hex-formatted so the
// per-keymap pin in tests/test_macropad_protocol.py can parse them.
#define TUNL_PROTOCOL_V     0x02
#define TUNL_OLED_COLS      0x15   // 21
#define TUNL_OLED_LINES     0x04
#define TUNL_LED_COUNT      0x10   // 16
#define TUNL_LEDS_PER_BANK  0x08
#define TUNL_ARG_COUNT      0x13   // 19 LAYOUT arg indices, 0-18 (row*5+col)
#define TUNL_ENC_COUNT      0x03   // enc0 speed, enc1 volume, enc2 (big) session scroll

// The stock kb16.c paints the DOIO logo for OLED_LOGO_TIMEOUT ms before it hands
// the panel to oled_task_user() (see keyboards/doio/kb16/kb16.c — the #ifndef
// there means this keymap-level value wins). 5000 ms of logo on every plug-in
// reads as "the pad is broken"; 800 ms reads as a boot flash.
#define OLED_LOGO_TIMEOUT 800

// The driver's default is OLED_TIMEOUT 60000: blank the panel after 60 s with no
// key activity, and only turn it back on when a key is pressed. That is right for
// a layer indicator and WRONG for a host-driven status display — the pad would go
// dark exactly when the user is reading it instead of typing on it. 0 = never sleep.
#define OLED_TIMEOUT 0

/* ---------------------------------------------------------------------------
 * ws2812 BIT-BANG RETIMING — the actual cure for the random LED corruption.
 *
 * ⚠ The 2026-08-21 record blamed INTERRUPT COLLISION. That theory is REFUTED
 * (disassembly, QMK 0.33.13-8-g96c3e85e59, 2026-08-27): ws2812_flush() runs
 * entirely inside chSysLock(), which raises BASEPRI to 0x30, and every interrupt
 * priority on this board is >= 3. Nothing can preempt the pulse train. The real
 * fault is that the emitted waveform sits on the EDGE of the WS2812B window, and
 * this board is not genuine ST silicon — keyboards/doio/kb16/rev2/readme.md:5
 * calls out the APM32F103CBT6 clone, whose flash wait-states and bus timing make
 * a marginal waveform fail randomly instead of consistently.
 *
 * Cycle-counting the stock defaults at 72 MHz (NOP_FUDGE 0.4 for STM32F1XX, so
 * NS_PER_CYCLE == 208 and each wait_ns() loop iteration is SIX nops):
 *
 *   T1H 900 ns nominal -> 4 iterations -> ~708 ns ACTUAL.  The WS2812B floor is
 *   650 ns, so the stock build had about four CPU cycles of margin on a "1" bit.
 *   Reset gap TRST 280 us nominal -> ~187 us ACTUAL, and recent WS2812B parts
 *   need >= 280 us to latch (drivers/led/ws2812.h:51-57).
 *
 * The cause of both shortfalls is the same: NS_PER_CYCLE (208 ns) OVERESTIMATES
 * what a loop iteration really costs (~139 ns once the fixed loop entry cost is
 * amortised), so every wait_ns() in the driver runs roughly a third short. A
 * short T1H plus a short latch gap is a chain that occasionally mis-samples a bit
 * and shows it as a wrong colour, and because rgb_matrix has NO dirty tracking of
 * its own (rgb_matrix.c:399-409 flushes all 16 LEDs unconditionally) a corrupted
 * send just SITS there on a static frame until something else forces a redraw.
 *
 * So: ask for numbers that are wrong in the same direction as the driver's own
 * error, and the emitted edges land in the centre of the spec window.
 *
 * ws2812.h:31-57 are all #ifndef, so these keymap-level values win.
 */

// Whole-bit window. T1L is derived as WS2812_TIMING - WS2812_T1H = 400 ns, which
// asks for 2 iterations (~389 ns actual) instead of the stock 1.
#define WS2812_TIMING 1500

// 1100 ns nominal -> 6 iterations -> ~847 ns ACTUAL, the centre of the 650-950 ns
// window a WS2812B accepts for a "1". Was ~708 ns, i.e. ~4 cycles off the floor.
#define WS2812_T1H 1100

// 420 us nominal -> ~280 us ACTUAL latch gap, the documented minimum for recent
// WS2812B revisions. Was ~187 us. This is the single largest contributor to a
// frame that half-latches and shows one wrong pixel.
#define WS2812_TRST_US 420

// Resulting emitted edges: T1H ~847 ns, T1L ~389 ns, T0H ~375 ns, T0L ~930 ns,
// reset ~280 us. One 16-LED frame is ~770 us with interrupts masked.

// MANDATORY under RGB_MATRIX_DRIVER = custom (see rules.mk). ws2812.h:59-63 only
// derives WS2812_LED_COUNT from RGBLIGHT_WS2812 or RGB_MATRIX_WS2812, and the
// custom driver defines NEITHER — without this line ws2812_bitbang.c:79 fails to
// size ws2812_leds[]. keymap.c carries a _Static_assert pinning it to the matrix.
#define WS2812_LED_COUNT 16

// How often rgb_matrix is allowed to run a render+flush cycle (rgb_matrix.c:302).
//
// ⚠ SUPERSEDES the 100 ms value and its rationale from earlier on 2026-08-27.
// That number existed to throttle TRANSMISSIONS, on the theory that each
// retransmission was a fresh chance to collide with an interrupt. Transmissions
// are now gated properly — keymap.c wraps the driver and only touches the wire
// when the framebuffer actually changed (or every 2 s as a redundant refresh) —
// so this limit no longer controls the wire at all. It now only sets how often
// the cheap 48-byte memcmp runs, and 100 ms was quantising the 120 ms press flash
// into something that could read as a single frame. 20 ms keeps the flash crisp.
#define RGB_MATRIX_LED_FLUSH_LIMIT 20
