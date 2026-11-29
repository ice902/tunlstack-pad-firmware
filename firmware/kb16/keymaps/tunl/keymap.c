/* Copyright 2022 DOIO
 * Copyright 2022 HorrorTroll <https://github.com/HorrorTroll>
 * Copyright 2026 aioLABS Limited — TUNLstack macropad firmware v2
 * Changed by aioLABS Limited from QMK's keyboards/doio/kb16/keymaps/default/keymap.c
 * between 2026-08-15 and 2026-08-27; later changes are dated in this repository's history.
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 2 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 *
 * ---------------------------------------------------------------------------
 * TUNLstack macropad — dumb renderer + edge reporter.
 *
 * ALL logic lives host-side in tools/macropad/padd.py. This firmware does exactly
 * four things:
 *   1. paints the 16 LEDs from a host-pushed RGB framebuffer,
 *   2. prints a host-pushed 4x21 ASCII buffer on the OLED,
 *   3. reports every key edge and encoder detent to the host over Raw HID,
 *   4. falls back to a self-contained dim-ice breathing idle when the host stops
 *      framing (watchdog), so a dead daemon looks asleep rather than broken.
 *
 * The ONE exception to "no logic here" is the right-hand column plus one corner:
 * the three encoder CLICKS emit TUNLstack's fixed contract chords, so operator /
 * dictation / voice-nav keep working when padd.py is not running, and the
 * bottom-right key is a plain KC_ENT passthrough. Win32 hotkeys are device
 * agnostic — the pad emitting the identical chord fires the same tray handler.
 *
 * Phase 2 made this firmware USER-INDEPENDENT: not one personal hotkey binding is
 * baked in any more, so a single published .bin serves every install and nobody
 * has to reflash to match their own chords. See the contract-chord block below.
 *
 * Protocol contract: tunl_protocol.h (cross-pinned to tools/macropad/protocol.py
 * by tests/test_macropad_protocol.py).
 * Plan: the TUNLstack macropad phase 1 plan (2026-08-14, Task 5), reworked by
 *       the phase 2 dual-binding plan (2026-08-16, Task 2).
 * ---------------------------------------------------------------------------
 */

#include QMK_KEYBOARD_H

#include <string.h>

#include "tunl_protocol.h"

#ifdef RAW_ENABLE
#    include "raw_hid.h"
#endif

#ifdef RGB_MATRIX_ENABLE
/* rules.mk sets RGB_MATRIX_DRIVER = custom, so rgb_matrix_drivers.c neither
 * includes this header nor defines a `rgb_matrix_driver` — both are ours now.
 *
 * ⛔ NEVER get this include by #define-ing RGB_MATRIX_WS2812 instead. That macro
 * re-arms rgb_matrix_drivers.c:149, which would define its own
 * `const rgb_matrix_driver_t rgb_matrix_driver` and collide with ours at link. */
#    include "ws2812.h"
#endif

/* ---------------------------------------------------------------------------
 * CONTRACT CHORDS — fixed, published, user-independent.
 *
 * Phase 1 baked one developer's PERSONAL bindings into this board, read live from
 * `curl -s http://127.0.0.1:19275/config/hotkeys` (ctrl+shift+; , ctrl+shift+j ,
 * ctrl+shift+f23 , printscreen). That is GONE. A .bin we hand to a customer has
 * to work on an install whose owner has never touched a hotkey, and re-baking a
 * personal chord means a personal reflash — the exact thing Phase 2 removes.
 *
 * The pad now emits FIXED chords which TUNLstack registers as SECONDARY bindings
 * (`hotkeys.secondary.*`), alongside whatever primary chord the user chose:
 *
 *   ctrl+shift+F13 -> operator key            (hotkeys.secondary.tunlstack)
 *   ctrl+shift+F14 -> dictation, hold-to-talk (hotkeys.secondary.dictation)
 *   ctrl+shift+F15 -> voice-nav push-to-talk  (hotkeys.secondary.voice_nav)
 *   ctrl+shift+F16 -> snip. RESERVED, DELIBERATELY BOUND TO NOTHING HERE: the
 *                     KB16 has only three clicks and snip lost its grid key in
 *                     the Phase-2 reshape. Documented so no later work spends
 *                     F16 on something else and collides with snip's slot.
 *
 * F13-F16 are chosen because they are bare-safe: nothing in Windows or VS Code
 * claims them, so the chords cannot be stolen out from under the pad.
 * NEVER assign ctrl+shift+F22 here — that one is already taken by hotkeys.encore.
 *
 * Why holds still work from a macropad:
 *   * a QMK encoder click is an ordinary matrix key, so it produces real press
 *     and release edges — hold-to-talk and push-to-talk come free;
 *   * the hold itself is detected by polling GetAsyncKeyState on the chord's
 *     virtual key (tray/hotkeys.py::_dictation_hold_detector), which is device
 *     agnostic — a held pad key reads exactly like a held keyboard key.
 *
 * Naming: these are TL_* rather than KC_* because KC_OPER is a REAL QMK keycode
 * (quantum/keycodes.h:264) — #define-ing over it would shadow a core keycode.
 * --------------------------------------------------------------------------- */
#define TL_OPER LCTL(LSFT(KC_F13))  // operator key
#define TL_DICT LCTL(LSFT(KC_F14))  // dictation, hold-to-talk
#define TL_VNAV LCTL(LSFT(KC_F15))  // voice-nav push-to-talk

/* >>> KNOB MAP — VERIFIED on the bench 2026-08-16 (Phase-2 live-verify item 1).
 *
 * Physical survey: enc0 = top-left small knob, enc1 = top-right small knob,
 * enc2 = the BIG knob. The approved design wants the BIG knob on dictation — it
 * sits beside the bottom-right Enter key, so you dictate and then send without
 * moving your hand — and the two small knobs on operator and voice-nav.
 *
 * These three lines ARE the entire mapping. If a knob ever does the wrong job,
 * REORDER THESE THREE LINES and reflash — nothing else in the firmware, and
 * nothing in the daemon, encodes which knob does what.
 * <<< */
#define TL_CLICK_ENC0 TL_OPER  // top-left small knob  -> operator
#define TL_CLICK_ENC1 TL_VNAV  // top-right small knob -> voice-nav
#define TL_CLICK_ENC2 TL_DICT  // BIG knob             -> dictation

enum layer_names { _BASE };

/* Single layer. Everything the daemon owns is KC_NO: the pad reports the edge and
 * the host decides what it means, so a remap is a one-line daemon change instead
 * of a reflash. That covers all 12 session keys and three of the four bottom-row
 * keys (Play/Resume, Skip, Reply).
 *
 * Only four positions emit a real keycode: the three encoder clicks (args 4, 9,
 * 14 — the contract chords above) and bottom-right Enter (arg 18, plain KC_ENT,
 * which the daemon deliberately ignores so it stays a normal Enter in whatever
 * has focus). Emitting a keycode and reporting the edge are independent —
 * process_record_user still reports an edge for every one of them.
 *
 * LAYOUT arg index = row * 5 + col. LED i <-> matrix [i/4][i%4] <-> arg i + i/4,
 * so the 16 grid keys are LEDs 0-15 in reading order and the encoder clicks have
 * no LED of their own.
 */
const uint16_t PROGMEM keymaps[][MATRIX_ROWS][MATRIX_COLS] = {
    /*  ┌───┬───┬───┬───┐  ┌───┐ ┌───┐
     *  │S1 │S2 │S3 │S4 │  │e0 │ │e1 │   rows 1-3 = session bank (LEDs 0-11)
     *  ├───┼───┼───┼───┤  └───┘ └───┘   row 4    = playback     (LEDs 12-15)
     *  │S5 │S6 │S7 │S8 │
     *  ├───┼───┼───┼───┤                turns:  e0 speed · e1 volume
     *  │S9 │S10│S11│S12│      ┌───┐             e2 session scroll
     *  ├───┼───┼───┼───┤      │e2 │     clicks: the contract chords above
     *  │Ply│Skp│Rpl│Ent│      └───┘
     *  └───┴───┴───┴───┘                Ent = the only real keystroke on the grid
     */
    [_BASE] = LAYOUT(
        KC_NO,   KC_NO,   KC_NO,   KC_NO,   TL_CLICK_ENC0,  /* S1-S4   | enc0 click */
        KC_NO,   KC_NO,   KC_NO,   KC_NO,   TL_CLICK_ENC1,  /* S5-S8   | enc1 click */
        KC_NO,   KC_NO,   KC_NO,   KC_NO,   TL_CLICK_ENC2,  /* S9-S12  | enc2 click */
        KC_NO,   KC_NO,   KC_NO,   KC_ENT)                  /* Play/Resume Skip Reply | Enter */
};

/* ---------------------------------------------------------------------------
 * Pad state
 * --------------------------------------------------------------------------- */

/* Two buffers so a frame commits atomically: LED_BANK_A stages LEDs 0-7,
 * LED_BANK_B stages 8-15 and then publishes the whole 16-LED frame. A frame torn
 * across the two USB reports would show half of the previous frame's session
 * colours for one render pass. */
static uint8_t led_pending[TUNL_LED_COUNT][3];
static uint8_t led_live[TUNL_LED_COUNT][3];

/* Initialised to SPACES, never zeros: the daemon's checksum of a blank buffer is
 * pinned at 0x80 (84 * 0x20 truncated to u8), which is what a freshly flashed pad
 * must report from STATUS before any OLED_LINE has arrived. */
static char oled_buf[TUNL_OLED_LINES][TUNL_OLED_COLS];

static uint16_t frame_count   = 0;
static uint32_t last_frame_ms = 0;
static bool     had_frame     = false;

/* Idle fallback colour: TUNLstack ice #38BDF8, breathed down to a few percent. */
#define TL_ICE_R 0x38
#define TL_ICE_G 0xBD
#define TL_ICE_B 0xF8

/* Compile-time pins on the facts the protocol header asserts about this board. */
#ifdef RAW_EPSIZE
_Static_assert(TUNL_REPORT_LEN == RAW_EPSIZE,
               "send_raw_hid() silently drops any report whose length != RAW_EPSIZE");
#endif
_Static_assert(TUNL_ARG_COUNT == (MATRIX_ROWS * MATRIX_COLS) - 1,
               "LAYOUT arg count must be the full matrix minus the phantom (3,4)");
#ifdef RGB_MATRIX_ENABLE
_Static_assert(TUNL_LED_COUNT == RGB_MATRIX_LED_COUNT, "framebuffer/LED count mismatch");
/* Under RGB_MATRIX_DRIVER = custom nothing derives WS2812_LED_COUNT for us
 * (ws2812.h:59-63 keys it off RGBLIGHT_WS2812 / RGB_MATRIX_WS2812, neither of
 * which is defined here), so config.h states it by hand and this pins the literal
 * to the matrix. Get it wrong and ws2812_leds[] is the wrong size — a silently
 * truncated or over-long pulse train, which is the exact class of bug the rest of
 * this change exists to remove. */
_Static_assert(WS2812_LED_COUNT == RGB_MATRIX_LED_COUNT,
               "config.h must define WS2812_LED_COUNT to match RGB_MATRIX_LED_COUNT");
#endif

/* ---------------------------------------------------------------------------
 * Raw HID
 * --------------------------------------------------------------------------- */

#ifdef RAW_ENABLE
static void tl_send(uint8_t ev, uint8_t a, uint8_t b) {
    uint8_t report[TUNL_REPORT_LEN];

    memset(report, 0, sizeof(report));
    report[0] = ev;
    report[1] = a;
    report[2] = b;
    /* Non-fatal when nobody is listening: the ChibiOS endpoint times out after
     * 100 ms once, latches `timed_out`, and short-circuits every later send to
     * TIME_IMMEDIATE (tmk_core/protocol/chibios/usb_driver.c:262-269). A dead
     * daemon therefore costs one 100 ms stall, not a wedged keyboard. */
    raw_hid_send(report, sizeof(report));
}
#else
static inline void tl_send(uint8_t ev, uint8_t a, uint8_t b) {
    (void)ev;
    (void)a;
    (void)b;
}
#endif

static bool tl_host_live(void) {
    return had_frame && (timer_elapsed32(last_frame_ms) < TUNL_WATCHDOG_MS);
}

#ifdef RAW_ENABLE
void raw_hid_receive(uint8_t *data, uint8_t length) {
    uint8_t response[TUNL_REPORT_LEN];

    if (length < TUNL_REPORT_LEN) {
        return;  // raw_hid_task always hands us a full report; a short one is noise
    }

    switch (data[0]) {
        case TUNL_CMD_LED_A:
            /* Stage only — no commit, no watchdog feed. */
            for (uint8_t i = 0; i < TUNL_LEDS_PER_BANK; i++) {
                memcpy(led_pending[i], &data[1 + (i * 3)], 3);
            }
            return;

        case TUNL_CMD_LED_B:
            for (uint8_t i = 0; i < TUNL_LEDS_PER_BANK; i++) {
                memcpy(led_pending[TUNL_LEDS_PER_BANK + i], &data[1 + (i * 3)], 3);
            }
            /* Bank B is the commit point: publish, count the frame, feed the dog. */
            memcpy(led_live, led_pending, sizeof(led_live));
            frame_count++;
            last_frame_ms = timer_read32();
            had_frame     = true;
            return;

        case TUNL_CMD_OLED_LINE:
            /* Bytes are stored RAW — the host already sanitised to printable ASCII
             * and padded to 21 columns, and the STATUS checksum only matches if we
             * sum exactly what it sent. */
            if (data[1] < TUNL_OLED_LINES) {
                memcpy(oled_buf[data[1]], &data[3], TUNL_OLED_COLS);
            }
            return;

        case TUNL_CMD_BOOTLOADER:
            /* Guarded: a stray 0x7C from any other Raw HID client must not drop a
             * live pad into DFU mid-session. */
            if (data[1] == TUNL_BOOT_MAGIC_0 && data[2] == TUNL_BOOT_MAGIC_1 &&
                data[3] == TUNL_BOOT_MAGIC_2 && data[4] == TUNL_BOOT_MAGIC_3) {
                bootloader_jump();  // stm32duino: bare NVIC_SystemReset, no reply
            }
            return;

        case TUNL_CMD_ECHO:
            /* Phase-0 semantics preserved: hand the buffer straight back. */
            raw_hid_send(data, length);
            return;

        case TUNL_CMD_STATUS: {
            uint32_t age_s = 0xFF;
            if (had_frame) {
                age_s = timer_elapsed32(last_frame_ms) / 1000;
                if (age_s > 0xFF) {
                    age_s = 0xFF;
                }
            }
            memset(response, 0, sizeof(response));
            response[0] = TUNL_EV_STATUS;
            response[1] = TUNL_PROTOCOL_V;
            response[2] = (uint8_t)(frame_count & 0xFF);
            response[3] = (uint8_t)(frame_count >> 8);
            response[4] = (uint8_t)age_s;
            response[5] = tl_host_live() ? 1 : 0;
            response[6] = tunl_oled_sum((const char(*)[TUNL_OLED_COLS])oled_buf);
            break;
        }

        case TUNL_CMD_PING:
            memset(response, 0, sizeof(response));
            response[0] = TUNL_CMD_PING;
            response[1] = TUNL_PING_MAGIC_0;
            response[2] = TUNL_PING_MAGIC_1;
            response[3] = TUNL_PING_MAGIC_2;
            response[4] = TUNL_PING_MAGIC_3;
            response[5] = TUNL_PROTOCOL_V;
            break;

        default:
            memset(response, 0, sizeof(response));
            response[0] = TUNL_EV_UNHANDLED;
            response[1] = data[0];
            break;
    }

    raw_hid_send(response, sizeof(response));
}
#endif

/* ---------------------------------------------------------------------------
 * Edge reporting
 * --------------------------------------------------------------------------- */

bool process_record_user(uint16_t keycode, keyrecord_t *record) {
    uint8_t arg = (uint8_t)((record->event.key.row * MATRIX_COLS) + record->event.key.col);

    /* EVERY position reports, the chord-emitting encoder clicks and KC_ENT
     * included — one uniform rule beats four exceptions, and the daemon decides
     * what an edge means.
     *
     * ⚠ Reporting is NOT a request to act. For the three knob clicks the daemon
     * deliberately does NOTHING (actions.py::_dispatch_key returns None for
     * CHORD_ARGS): the chord this key just typed IS the action, so a service
     * call on top of it would fire that action twice per press. Same for
     * KC_ENT, whose edge exists only to drive the press flash. Do not "wire up"
     * these four args in the daemon.
     *
     * (3,4) is a phantom matrix position with no LAYOUT arg, so it is filtered
     * out. */
    if (arg < TUNL_ARG_COUNT) {
        tl_send(TUNL_EV_KEY, arg, record->event.pressed ? 1 : 0);
    }

    return true;  // never swallow: the click chords and KC_ENT must reach the OS
}

#ifdef ENCODER_ENABLE
bool encoder_update_user(uint8_t index, bool clockwise) {
    tl_send(TUNL_EV_ENC, index, clockwise ? 1 : 0);

    /* false STOPS here. Returning true would let the weak encoder_update_kb()
     * tap KC_VOLU / KC_VOLD (quantum/encoder.c:155-175) and every knob would
     * double as a system volume control. */
    return false;
}
#endif

/* ---------------------------------------------------------------------------
 * LEDs
 * --------------------------------------------------------------------------- */

#ifdef RGB_MATRIX_ENABLE

/* ---------------------------------------------------------------------------
 * Dirty-gated, redundant ws2812 driver
 *
 * WHY THIS EXISTS (root cause, disassembly-verified 2026-08-27 against QMK
 * 0.33.13-8-g96c3e85e59 — this SUPERSEDES the 2026-08-21 interrupt-collision
 * theory, which is REFUTED: ws2812_flush() runs entirely under chSysLock(), i.e.
 * BASEPRI 0x30, and every interrupt on this board is priority >= 3):
 *
 *   The board is an APM32F103CBT6 clone (keyboards/doio/kb16/rev2/readme.md:5)
 *   bit-banging its chain with a waveform that sat on the edge of the WS2812B
 *   window. config.h now recentres that waveform. But a marginal send is only
 *   half the problem — the other half is that rgb_matrix has NO dirty tracking:
 *   rgb_task_flush() calls the driver's flush() on EVERY cycle and the stock
 *   ws2812 driver re-bit-bangs all 16 LEDs whether or not a single byte moved
 *   (rgb_matrix.c:399-409). On a STATIC frame that means thousands of identical
 *   sends an hour, each one a fresh chance to corrupt, and a corrupted pixel then
 *   persists because the next send is byte-identical to the last.
 *
 * So this wrapper does two things the stock driver cannot:
 *   1. it only touches the wire when the frame actually CHANGED, which removes
 *      almost all of the corruption opportunities on a static pad; and
 *   2. when it does send, it sends the frame more than once, so a corrupted send
 *      is repaired microseconds later instead of sitting there.
 *
 * ⚠ THE COMPARE MUST BE WHOLE-BUFFER AT FLUSH TIME. An incremental "set_color was
 * called, mark dirty" flag looks equivalent and is WORTHLESS here: our effect is
 * RGB_MATRIX_SOLID_COLOR, which writes every LED (black) on every render cycle
 * before rgb_matrix_indicators_user paints over it (solid_color_anim.h:5-11), so
 * such a flag would be set on 100% of cycles and gate nothing. Hence the mirror /
 * shadow pair and the memcmp.
 *
 * Threading: flush() is main-thread only (rgb_matrix_task <- quantum_task), so
 * plain statics need no synchronisation. RGB_MATRIX_SLEEP is not in this build,
 * which would otherwise be a second flush caller. timer_read32()/timer_elapsed32()
 * rather than sync_timer_* — this is a single-half board with no split transport.
 * --------------------------------------------------------------------------- */

/* Redundant refresh even when nothing changed. Cheap insurance against a pixel
 * that got corrupted by something outside our model (a brown-out on the data
 * line, a hot-plug transient) and would otherwise never be repainted. */
#define TL_REFRESH_PERIOD_MS 2000

/* How many back-to-back sends per transmission when the host is driving.
 * ws2812_flush() already ends with the reset/latch wait INSIDE its own
 * chSysLock(), so consecutive calls need no inter-send delay and the interrupt
 * mask is released between them. 3 x ~770 us is ~2.3 ms of masked time per
 * changed frame at padd.py's 10 Hz — invisible.
 *
 * ⚠ The dead-daemon idle breathe deliberately gets 1, not 3: it dirties the
 * buffer on its own schedule and has no host to lose frames from, so tripling its
 * wire load would buy nothing and undo the whole point of gating. */
#define TL_FLUSH_REDUNDANCY 3

/* What set_color() has been told to paint (this render cycle). */
static uint8_t tl_mirror[TUNL_LED_COUNT][3];
/* What the chain actually last received. Initialised to 0xFF — a value no frame
 * can produce as a whole buffer — so the very first compare is always dirty. */
static uint8_t tl_shadow[TUNL_LED_COUNT][3];

static uint32_t tl_last_send_ms = 0;
/* Load-bearing on init: the shadow seed above already forces the first send, and
 * this forces it again after any re-init, so the pad can never come up showing a
 * frame the chain never got. */
static bool tl_force_send = true;

static void tl_rgb_init(void) {
    ws2812_init();

    memset(tl_mirror, 0x00, sizeof(tl_mirror));
    memset(tl_shadow, 0xFF, sizeof(tl_shadow));
    tl_last_send_ms = timer_read32();
    tl_force_send   = true;
}

static void tl_rgb_set_color(int index, uint8_t red, uint8_t green, uint8_t blue) {
    if (index >= 0 && index < TUNL_LED_COUNT) {
        tl_mirror[index][0] = red;
        tl_mirror[index][1] = green;
        tl_mirror[index][2] = blue;
    }
    /* Still delegate: ws2812_leds[] IS the transmit buffer, so the real driver has
     * to see every write or flush() would send stale bytes. */
    ws2812_set_color(index, red, green, blue);
}

static void tl_rgb_set_color_all(uint8_t red, uint8_t green, uint8_t blue) {
    for (uint8_t i = 0; i < TUNL_LED_COUNT; i++) {
        tl_rgb_set_color(i, red, green, blue);
    }
}

static void tl_rgb_flush(void) {
    bool dirty = memcmp(tl_mirror, tl_shadow, sizeof(tl_mirror)) != 0;
    bool stale = timer_elapsed32(tl_last_send_ms) >= TL_REFRESH_PERIOD_MS;

    if (!dirty && !stale && !tl_force_send) {
        return;  // the wire already carries exactly this frame — leave it alone
    }

    uint8_t sends = tl_host_live() ? TL_FLUSH_REDUNDANCY : 1;
    for (uint8_t n = 0; n < sends; n++) {
        ws2812_flush();
    }

    memcpy(tl_shadow, tl_mirror, sizeof(tl_shadow));
    tl_last_send_ms = timer_read32();
    tl_force_send   = false;
}

/* The symbol rgb_matrix_drivers.c would have defined for us under
 * RGB_MATRIX_DRIVER = ws2812 (rgb_matrix_drivers.h:40-51). */
const rgb_matrix_driver_t rgb_matrix_driver = {
    .init          = tl_rgb_init,
    .flush         = tl_rgb_flush,
    .set_color     = tl_rgb_set_color,
    .set_color_all = tl_rgb_set_color_all,
};

/* 4 s triangle wave, ~6% -> ~20% brightness. Deliberately host-independent: this
 * is what the pad shows when padd.py is dead, so it may not depend on any frame.
 *
 * QUANTISED to 8 discrete levels ON PURPOSE (2026-08-27). A continuous ramp
 * produced a different framebuffer on essentially every render tick, so
 * tl_rgb_flush()'s compare would be dirty 100% of the time and an idle pad with a
 * dead daemon would hammer the chain exactly as hard as a live playback wash —
 * the opposite of what the gating is for. Eight steps across the 2 s half-period
 * means the frame holds still for ~250 ms at a stretch and the wire genuinely
 * rests between steps, while the breathe still reads as smooth at this depth. */
#define TL_BREATHE_STEPS 8

static uint8_t tl_breathe(void) {
    uint16_t phase = (uint16_t)(timer_read32() % 4000);
    uint16_t tri   = (phase < 2000) ? phase : (uint16_t)(4000 - phase);  // 0..2000

    /* 2001, not 2000: tri reaches 2000 inclusive, and dividing by the exclusive
     * bound keeps the top step at TL_BREATHE_STEPS - 1 instead of overflowing. */
    uint8_t step = (uint8_t)((tri * TL_BREATHE_STEPS) / 2001);  // 0..7

    return (uint8_t)(16 + ((step * 36) / (TL_BREATHE_STEPS - 1)));  // 16..52 of 255
}

bool rgb_matrix_indicators_user(void) {
    if (tl_host_live()) {
        /* Straight blit of the host frame — no scaling, no gamma, no cleverness.
         * The daemon owns the colour grammar and expects the bytes it sent. */
        for (uint8_t i = 0; i < TUNL_LED_COUNT; i++) {
            rgb_matrix_set_color(i, led_live[i][0], led_live[i][1], led_live[i][2]);
        }
    } else {
        uint8_t level = tl_breathe();
        uint8_t r     = (uint8_t)((TL_ICE_R * level) / 255);
        uint8_t g     = (uint8_t)((TL_ICE_G * level) / 255);
        uint8_t b     = (uint8_t)((TL_ICE_B * level) / 255);

        for (uint8_t i = 0; i < TUNL_LED_COUNT; i++) {
            rgb_matrix_set_color(i, r, g, b);
        }
    }

    return false;
}
#endif

/* ---------------------------------------------------------------------------
 * OLED
 * --------------------------------------------------------------------------- */

#ifdef OLED_ENABLE
/* Write exactly TUNL_OLED_COLS characters at the start of `line`.
 *
 * oled_write_ln() is NOT usable here: with a full-width 21-char row the cursor
 * lands at byte 126 of a 128-byte page, oled_advance_page() computes
 * (128 - 126) / 6 == 0 padding chars, and the cursor never reaches the next
 * line — every row after the first would land two pixels into the wrong place.
 * Setting the cursor explicitly per line sidesteps the whole thing. */
static void tl_oled_row(uint8_t line, const char *src) {
    char row[TUNL_OLED_COLS + 1];

    memcpy(row, src, TUNL_OLED_COLS);
    row[TUNL_OLED_COLS] = '\0';
    oled_set_cursor(0, line);
    oled_write(row, false);
}

/* Space-pad a C string to a full row so it overwrites whatever was there. */
static void tl_oled_text(uint8_t line, const char *text) {
    char    row[TUNL_OLED_COLS];
    uint8_t i = 0;

    memset(row, ' ', sizeof(row));
    while (i < TUNL_OLED_COLS && text[i] != '\0') {
        row[i] = text[i];
        i++;
    }
    tl_oled_row(line, row);
}

bool oled_task_user(void) {
    static bool wiped = false;

    /* One wipe when kb16.c's logo phase hands the panel over. The text grid is
     * 21 * 6 = 126 px of a 128 px panel, so the two trailing pixel columns are
     * never written by tl_oled_row() and would keep the DOIO logo's edge forever. */
    if (!wiped) {
        oled_clear();
        wiped = true;
    }

    if (tl_host_live()) {
        for (uint8_t line = 0; line < TUNL_OLED_LINES; line++) {
            tl_oled_row(line, oled_buf[line]);
        }
    } else {
        tl_oled_text(0, "TUNL pad idle");
        tl_oled_text(1, "");
        tl_oled_text(2, "waiting for padd.py");
        tl_oled_text(3, "");
    }

    return false;
}
#endif

/* ---------------------------------------------------------------------------
 * Init
 * --------------------------------------------------------------------------- */

void keyboard_post_init_user(void) {
    /* SPACES, not zeros — see the oled_buf declaration. */
    memset(oled_buf, ' ', sizeof(oled_buf));
    memset(led_pending, 0, sizeof(led_pending));
    memset(led_live, 0, sizeof(led_live));

#ifdef RGB_MATRIX_ENABLE
    /* EEPROM-proof black canvas. Whatever the stock firmware left behind
     * (cycle_up_down animation, a stray hue, RGB toggled off via the old _FN2
     * layer), the pad comes up black and ONLY rgb_matrix_indicators_user paints.
     *
     * The enable is load-bearing, not belt-and-braces: rgb_matrix_task() gates the
     * indicator hooks behind `if (effect)`, and a disabled matrix forces effect 0
     * (rgb_matrix.c:324, :421) — every LED would stay dark no matter what the host
     * sends. _noeeprom everywhere so we never burn write cycles on a 10 Hz surface. */
    rgb_matrix_enable_noeeprom();
    rgb_matrix_mode_noeeprom(RGB_MATRIX_SOLID_COLOR);
    rgb_matrix_sethsv_noeeprom(0, 0, 0);
#endif
}
