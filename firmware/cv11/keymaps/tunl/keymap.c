/* Copyright 2026 The TUNLstack pad firmware authors — TUNLstack macropad firmware v2 (CV11, Tier B)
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
 * g_led_config below is copied verbatim from the community CV11 port's Vial
 * keymap (SPDX-License-Identifier: BSD-2-Clause) — see the comment on that block.
 *
 * ---------------------------------------------------------------------------
 * TUNLstack macropad — dumb renderer + edge reporter.
 *
 * ALL logic lives host-side in tools/macropad/padd.py. This firmware does exactly
 * three things:
 *   1. paints the 11 LEDs from a host-pushed RGB framebuffer,
 *   2. reports every key edge and encoder detent to the host over Raw HID,
 *   3. falls back to a self-contained dim-ice breathing idle when the host stops
 *      framing (watchdog), so a dead daemon looks asleep rather than broken.
 *
 * The KB16 does a fourth thing — an OLED — and this pad has no screen, which is
 * also why STATUS byte 6 carries an LED-framebuffer checksum here instead of an
 * OLED checksum: on a screenless pad it is the only thing that can catch a
 * wrong-LED-order blit.
 *
 * The ONE exception to "no logic here" is the two contract chords plus Enter:
 * the knob click and the standalone key emit TUNLstack's fixed contract chords,
 * so dictation and the operator key keep working when padd.py is not running,
 * and the grid's top-left key is a plain KC_ENT passthrough. Win32 hotkeys are
 * device agnostic — the pad emitting the identical chord fires the same tray
 * handler.
 *
 * Phase 2 made this firmware USER-INDEPENDENT: not one personal hotkey binding is
 * baked in any more, so a single published image serves every install and nobody
 * has to reflash to match their own chords. See the contract-chord block below.
 *
 * Protocol contract: tunl_protocol.h (cross-pinned to tools/macropad/protocol.py
 * by tests/test_macropad_protocol.py). Board geometry is declared by THIS keymap's
 * config.h, not by the header — one header, two boards.
 * Design: the TUNLstack CV11 control-profile design (2026-08-28)
 * Plan:   the CV11 control-profile plan (2026-08-28, Task 9)
 * ---------------------------------------------------------------------------
 */

#include QMK_KEYBOARD_H

#include <string.h>

#include "tunl_protocol.h"

#ifdef RAW_ENABLE
#    include "raw_hid.h"
#endif

/* USB_DRIVER and restart_usb_driver() for the boot-time USB re-announce below.
 * This board is STM32F103, so QMK's ChibiOS USB layer is always the one linked. */
#include "usb_main.h"

/* ⛔ NO ws2812.h include and NO custom rgb_matrix_driver here. The KB16 keymap
 * needs both because its rules.mk sets RGB_MATRIX_DRIVER = custom for a dirty-gated
 * BIT-BANG wrapper. This board clocks the chain from TIM4_CH4 + DMA1 stream 7 in
 * hardware, so it stays on QMK's stock ws2812 rgb_matrix driver and rgb_matrix_drivers.c
 * defines `rgb_matrix_driver` for us. Adding the KB16's wrapper here would be a
 * duplicate-symbol link error at best and a bit-banged LED chain at worst. */

/* ---------------------------------------------------------------------------
 * CONTRACT CHORDS — fixed, published, user-independent.
 *
 * Phase 1 baked one developer's PERSONAL bindings into the KB16, read live from
 * `curl -s http://127.0.0.1:19275/config/hotkeys` (ctrl+shift+; , ctrl+shift+j ,
 * ctrl+shift+f23 , printscreen). That is GONE. A build we hand to a customer has
 * to work on an install whose owner has never touched a hotkey, and re-baking a
 * personal chord means a personal reflash — the exact thing Phase 2 removes.
 *
 * The pad emits FIXED chords which TUNLstack registers as SECONDARY bindings
 * (`hotkeys.secondary.*`), alongside whatever primary chord the user chose:
 *
 *   ctrl+shift+F13 -> operator key            (hotkeys.secondary.tunlstack)
 *   ctrl+shift+F14 -> dictation, hold-to-talk (hotkeys.secondary.dictation)
 *   ctrl+shift+F15 -> voice-nav push-to-talk  (hotkeys.secondary.voice_nav).
 *                     ⚠ RESERVED AND UNUSED ON THIS MAP as of the V2 reshape
 *                     (2026-08-28 evening): voice-nav came OFF the pad so
 *                     grid rows 2-3 could become a six-key session bank. The
 *                     define stays because the CHORD is a published contract —
 *                     documented here so no later work spends F15 on something
 *                     else and collides with voice-nav's slot.
 *   ctrl+shift+F16 -> snip. RESERVED, DELIBERATELY BOUND TO NOTHING HERE: the
 *                     KB16 has only three clicks and snip lost its grid key in
 *                     the Phase-2 reshape. Documented so no later work spends
 *                     F16 on something else and collides with snip's slot.
 *                     ⚠ V1 of this map had the room and took the OTHER route —
 *                     a plain KC_PSCR grid key, which `hotkeys.snip` answers
 *                     through a device-agnostic low-level hook. The V2 reshape
 *                     spent that key on a session, so snip is off this pad too
 *                     and F16 stays reserved and unassigned exactly as before.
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
#define TL_VNAV LCTL(LSFT(KC_F15))  // voice-nav PTT — UNUSED on the V2 map; the
                                    // define holds the published chord's slot

/* >>> KNOB MAP — one encoder on this board, not the KB16's three.
 *
 * TURN is speed (EV_ENC index 0, the daemon owns what it means). CLICK is the
 * matrix key at column 0 and it is mapped in keymaps[] below, not here: with a
 * single knob there is nothing to reorder, so the KB16's three TL_CLICK_ENCn
 * indirection lines would be ceremony. If the click ever has to do a different
 * job, change col 0 in keymaps[] and reflash — nothing else in the firmware, and
 * nothing in the daemon, encodes which knob does what.
 * <<< */

enum layer_names { _BASE };

/* Single layer, 1x11 direct scan. LED index == matrix column == LAYOUT arg.
 *
 * >>> THE V2 MAP (ruled 2026-08-28 evening, at the pad). V1 gave the
 * grid four firmware chords, a three-key transport row and three spares, and no
 * session keys at all. Live use said the opposite: the pad's value is REACHING A
 * CHAT. So grid rows 2-3 are a six-key SESSION BANK in reading order, the top row
 * is Enter / play / skip, and voice-nav, snip, reply-now and the spares came off
 * the pad. The two contract chords and the one knob are unchanged. <<<
 *
 * col 0 = knob click   (⚠ ALSO THE BOOTMAGIC KEY)   col 1 = standalone, top right
 * cols 2-4  grid top row (Enter/play/skip)   cols 5-10  grid rows 2-3 (sessions)
 *
 * THREE positions emit a real keycode: two contract chords plus Enter. The daemon
 * deliberately does NOTHING on those three edges - the chord this key just typed IS
 * the action, so a service call on top of it would fire twice per press (the same
 * rule actions.py:377-380 states for the KB16's knob clicks).
 *
 * The other EIGHT keys are KC_NO on purpose - play, skip and the six session keys
 * alike: the pad reports the edge and the host decides what it means, so re-cutting
 * this half of the map is a one-line daemon change with NO REFLASH. Same discipline
 * as the KB16's twelve session keys.
 */
const uint16_t PROGMEM keymaps[][MATRIX_ROWS][MATRIX_COLS] = {
    /*         ┌───┐                    col 0  = knob click (dictation)
     *   ┌───┐ │e0 │                    col 1  = standalone key (operator)
     *   │Op │ └───┘                    cols 2-4   = grid top     (LEDs 2-4)
     *   └───┘                          cols 5-7   = grid row 2   (LEDs 5-7)
     *   ┌───┬───┬───┐                  cols 8-10  = grid row 3   (LEDs 8-10)
     *   │Ent│Ply│Skp│                  turn: e0 speed
     *   ├───┼───┼───┤                  click: e0 = dictation contract chord
     *   │ 1 │ 2 │ 3 │
     *   ├───┼───┼───┤   Ent is the only plain keystroke on the grid; Ply/Skp and
     *   │ 4 │ 5 │ 6 │   session keys 1-6 are edge-report only, the daemon's to act on.
     *   └───┴───┴───┘
     */
    [_BASE] = LAYOUT(
        TL_DICT,  TL_OPER,                     /* knob click | standalone */
        KC_ENT,   KC_NO,    KC_NO,             /* grid top:   Enter | Play | Skip */
        KC_NO,    KC_NO,    KC_NO,             /* grid row 2: session keys 1-3 */
        KC_NO,    KC_NO,    KC_NO)             /* grid row 3: session keys 4-6 */
};

/* ---------------------------------------------------------------------------
 * Pad state
 * --------------------------------------------------------------------------- */

/* Two buffers so a frame commits atomically: LED_CHUNK stages into led_pending and
 * the report carrying commit=1 publishes the whole 11-LED frame. A frame torn
 * across two USB reports would show half of the previous frame's session colours
 * for one render pass. */
static uint8_t led_pending[TUNL_LED_COUNT][3];
static uint8_t led_live[TUNL_LED_COUNT][3];

static uint16_t frame_count   = 0;
static uint32_t last_frame_ms = 0;
static bool     had_frame     = false;

/* Idle fallback colour: TUNLstack ice #38BDF8, breathed down to a few percent. */
#define TL_ICE_R 0x38
#define TL_ICE_G 0xBD
#define TL_ICE_B 0xF8

/* Compile-time pins on the facts the protocol header asserts about this board. */
#ifdef RAW_EPSIZE
/* RAW_EPSIZE is defined NOWHERE in the CV11 port, so QMK's default 32 applies and
 * this holds. Assert it anyway - that IS the point: send_raw_hid() silently drops
 * any report whose length != RAW_EPSIZE. */
_Static_assert(TUNL_REPORT_LEN == RAW_EPSIZE,
               "send_raw_hid() silently drops any report whose length != RAW_EPSIZE");
#endif
/* No phantom cell on this board - the KB16 version subtracts one. */
_Static_assert(TUNL_ARG_COUNT == (MATRIX_ROWS * MATRIX_COLS),
               "LAYOUT arg count must be the full 1x11 matrix");
#ifdef RGB_MATRIX_ENABLE
_Static_assert(TUNL_LED_COUNT == RGB_MATRIX_LED_COUNT, "framebuffer/LED count mismatch");
#endif
/* ⛔ The KB16's fourth assert (WS2812_LED_COUNT == RGB_MATRIX_LED_COUNT) is DROPPED:
 * it is only needed under RGB_MATRIX_DRIVER = custom, which this board does not use. */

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
        case TUNL_CMD_LED_CHUNK: {
            uint8_t off   = data[1];
            uint8_t count = data[2];
            if (count > TUNL_LED_CHUNK_MAX) { return; }
            for (uint8_t i = 0; i < count; i++) {
                uint8_t led = (uint8_t)(off + i);
                if (led >= TUNL_LED_COUNT) { break; }
                memcpy(led_pending[led], &data[4 + (i * 3)], 3);
            }
            if (data[3]) {
                /* commit=1 is the frame publish - exactly what LED_BANK_B does on the
                 * KB16: publish, count the frame, feed the dog. A frame torn across
                 * two reports would show half the previous frame for one render pass. */
                memcpy(led_live, led_pending, sizeof(led_live));
                frame_count++;
                last_frame_ms = timer_read32();
                had_frame     = true;
            }
            return;
        }

        case TUNL_CMD_BOOTLOADER:
            /* Guarded: a stray 0x7C from any other Raw HID client must not drop a
             * live pad into DFU mid-session.
             *
             * ⚠ LOAD-BEARING ON THIS BOARD. VIA's 0x0B id_bootloader_jump does not
             * exist in our builds (VIA_ENABLE = no, and via.c would collide with
             * raw_hid_receive() anyway), so this guarded command is the ONLY
             * unattended reflash path. The other two routes are both physical:
             * bootmagic (hold the knob click while plugging in) and SWD. */
            if (data[1] == TUNL_BOOT_MAGIC_0 && data[2] == TUNL_BOOT_MAGIC_1 &&
                data[3] == TUNL_BOOT_MAGIC_2 && data[4] == TUNL_BOOT_MAGIC_3) {
                bootloader_jump();  // cv11.c: DAPBoot magic at 0x20004000 + NVIC_SystemReset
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
            /* Byte 6 is oled_sum on the KB16 and the LED-FRAMEBUFFER checksum here.
             * It proves the same property - "the pad is showing the bytes we sent" -
             * and on a screenless pad it is the ONLY thing that can catch a
             * wrong-LED-order blit. */
            response[6] = tunl_led_sum((const uint8_t(*)[3])led_live);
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
            /* The pad declares its own shape. A protocol-0x02 pad leaves these as
             * zero padding and the host assumes the KB16 geometry. */
            response[6] = TUNL_LED_COUNT;
            response[7] = TUNL_ARG_COUNT;
            response[8] = TUNL_ENC_COUNT;
            response[9] = 0x00;   /* flags: bit 0 = OLED present. This pad has none. */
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
    /* 1x11 direct scan: the LAYOUT arg IS the matrix column. No row term, and no
     * phantom position to filter - unlike the KB16's (3,4). */
    uint8_t arg = (uint8_t)record->event.key.col;

    /* EVERY position reports, the two chord keys and KC_ENT included - one
     * uniform rule beats three exceptions, and the daemon decides what an edge
     * means. Reporting is NOT a request to act (see the keymaps[] comment).
     *
     * ⚠ Col 0 does not NEED a real keycode for bootmagic: bootmagic_scan()
     * (quantum/bootmagic/bootmagic.c:63 at the QMK pin) reads
     * matrix_get_row(BOOTMAGIC_ROW) directly at boot, via bootmagic_should_reset()
     * (:55), before keymaps mean anything. It gets TL_DICT for the daemon-dead
     * reason, not the recovery one.
     * It still must never be swallowed. */
    if (arg < TUNL_ARG_COUNT) {
        tl_send(TUNL_EV_KEY, arg, record->event.pressed ? 1 : 0);
    }

    return true;  // never swallow: the chords and KC_ENT must reach the OS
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

/* ⚠ COPIED VERBATIM, INCLUDING THE WRONG COMMENT. The X coordinates below span
 * 0-60, not QMK's 0-224 canvas - the upstream comment claiming 0-224 is simply
 * wrong about its own data. On a position-dependent animation that would compress
 * every key into the left quarter of the canvas. It is HARMLESS FOR US: with
 * SOLID_COLOR as the only animation and rgb_matrix_indicators_user painting every
 * LED itself, nothing reads these coordinates. Do not "fix" them - a normalisation
 * would be an un-testable change to data no code path consumes.
 *
 * The matrix row {0,1,...,10} IS load-bearing: LED index == matrix column == arg.
 *
 * Source: agordon/qmk-vial-ymdk-cv11 @ 2ad5697d, src/vial-qmk/keyboards/ymdk/cv11/
 *         keymaps/vial/keymap.c:22-36 (SPDX-License-Identifier: BSD-2-Clause).
 * ⚠ It does NOT exist in the vendored board tree - that tree is the pure-QMK
 *   rgblight variant. This is the ONLY thing ever taken from the vial clone.
 */
led_config_t g_led_config = { {
    // Key Matrix to LED Index Mapping — 1x11 direct matrix
    { 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10 }
}, {
    // Physical positions: X 0-224, Y 0-64
    {0, 0},            {60, 0},       // Encoder btn (0), standalone key (1)
    {0, 21}, {30, 21}, {60, 21},      // Top row    (2-4)
    {0, 42}, {30, 42}, {60, 42},      // Middle row (5-7)
    {0, 64}, {30, 64}, {60, 64}       // Bottom row (8-10)
}, {
    LED_FLAG_KEYLIGHT, LED_FLAG_KEYLIGHT,
    LED_FLAG_KEYLIGHT, LED_FLAG_KEYLIGHT, LED_FLAG_KEYLIGHT,
    LED_FLAG_KEYLIGHT, LED_FLAG_KEYLIGHT, LED_FLAG_KEYLIGHT,
    LED_FLAG_KEYLIGHT, LED_FLAG_KEYLIGHT, LED_FLAG_KEYLIGHT
} };

/* 4 s triangle wave, ~6% -> ~20% brightness. Deliberately host-independent: this
 * is what the pad shows when padd.py is dead, so it may not depend on any frame.
 *
 * QUANTISED to 8 discrete levels ON PURPOSE (2026-08-27). On the KB16 a continuous
 * ramp produced a different framebuffer on essentially every render tick, so the
 * dirty-gated flush's compare would be dirty 100% of the time and an idle pad with
 * a dead daemon would hammer the chain exactly as hard as a live playback wash -
 * the opposite of what the gating was for. There is no dirty gate on this board
 * (stock ws2812 driver, PWM+DMA), so the quantisation costs nothing here and buys
 * the same look; it is carried verbatim so the two pads breathe identically. */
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
 * USB re-announce - recover a failed first enumeration without a cable replug
 *
 * Found 2026-10-03: after a UF2 flash the bootloader resets straight into this
 * firmware, QMK drops D+ for 50 ms and reconnects (init_usb_driver(),
 * tmk_core/protocol/chibios/usb_main.c:342-346), and Windows' FIRST enumeration
 * of the new image fails ("Device Descriptor Request Failed", Code 43). Windows
 * never retries on its own, so until now the pad needed one cable replug.
 *
 * So if the host has not CONFIGURED the pad (SET_CONFIGURATION; ChibiOS state
 * USB_ACTIVE) TL_USB_REANNOUNCE_MS after boot, the pad re-announces itself:
 * QMK's restart_usb_driver() (usb_main.c:349-375) holds D+ low for 50 ms and
 * reconnects, which the host's hub reports as a fresh plug-in. At most
 * TL_USB_REANNOUNCE_MAX tries (~2.5 s, 5 s, 7.5 s after boot), then it stops: a
 * pad on a charger, behind a sleeping host or on a host that really refuses it
 * must not flap forever.
 *
 * Once a host has configured the pad even once, this is inert until the next
 * power-up. It is a boot-time recovery, never a runtime watchdog, so PC sleep,
 * selective suspend and wake behave exactly as before.
 *
 * ⚠ It runs from BOTH hooks below. A host that gave up usually stops talking to
 * the port, the bus goes idle and ChibiOS enters USB_SUSPENDED. QMK then sits in
 * protocol_pre_task()'s suspend loop (tmk_core/protocol/chibios/chibios.c:178-201)
 * where housekeeping_task_user() never runs, but suspend_power_down_user() is
 * called every ~17 ms. restart_usb_driver() leaves USB_SUSPENDED, so the loop
 * exits and the normal main loop resumes.
 *
 * Neither bootloader route is involved: bootmagic is scanned before either hook
 * first runs, and 0x7C BOOT arrives over a configured link, which disarms this.
 * --------------------------------------------------------------------------- */
#define TL_USB_REANNOUNCE_MS  2500
#define TL_USB_REANNOUNCE_MAX 3

static bool     tl_usb_configured  = false;
static uint8_t  tl_usb_reannounces = 0;
static uint32_t tl_usb_last_try_ms = 0;  // 0 = boot: the timer starts in keyboard_init()

static void tl_usb_reannounce_task(void) {
    if (tl_usb_configured || tl_usb_reannounces >= TL_USB_REANNOUNCE_MAX) {
        return;
    }
    /* configuration != 0 also catches a host that configured the pad and then
     * suspended it before this ran (state USB_SUSPENDED, configuration kept). */
    if (USB_DRIVER.state == USB_ACTIVE || USB_DRIVER.configuration != 0) {
        tl_usb_configured = true;
        return;
    }
    if (timer_elapsed32(tl_usb_last_try_ms) < TL_USB_REANNOUNCE_MS) {
        return;
    }
    tl_usb_reannounces++;
    restart_usb_driver(&USB_DRIVER);  // blocks ~50 ms with D+ low; boot-time only
    tl_usb_last_try_ms = timer_read32();
}

void housekeeping_task_user(void) {
    tl_usb_reannounce_task();
}

void suspend_power_down_user(void) {
    tl_usb_reannounce_task();
}

/* ---------------------------------------------------------------------------
 * Init
 * --------------------------------------------------------------------------- */

void keyboard_post_init_user(void) {
    memset(led_pending, 0, sizeof(led_pending));
    memset(led_live, 0, sizeof(led_live));

#ifdef RGB_MATRIX_ENABLE
    /* EEPROM-proof black canvas. Whatever the previous firmware left behind (the
     * community Vial build's animation, a stray hue, RGB toggled off), the pad
     * comes up black and ONLY rgb_matrix_indicators_user paints.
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
