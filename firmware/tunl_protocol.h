// tunl_protocol.h - Raw HID protocol, pad half of the TUNLstack macropad contract.
//
// ONE header, TWO boards: doio/kb16 (16 LEDs, OLED, protocol 0x02) and ymdk/cv11
// (11 LEDs, screenless, protocol 0x03). It lives at tools/macropad/firmware/ and
// build.ps1 copies it into whichever keymap dir it is mirroring, AFTER the robocopy
// (/MIR would delete it first).
//
// The host half lives in tools/macropad/protocol.py. The two are CROSS-PINNED by
// tests/test_macropad_protocol.py, which regex-parses every TUNL_* define below and
// asserts the constant sets are EQUAL in both directions. Consequences:
//   * change a value here and you change it there, in the SAME commit;
//   * every TUNL_* define must be HEX-formatted (0x...) or the pin cannot see it and
//     the test fails loudly rather than letting the two halves drift.
//
// Wire shape: every report is 32 bytes. The host WRITES 33 (leading 0x00 report ID,
// TUNL_REPORT_ID) and READS 32. Byte 0 of the report is the command/event id.
//
// Host -> pad
//   0x01 LED_BANK_A    bytes 1..24 = R,G,B x LEDs 0-7   (session bank)
//   0x02 LED_BANK_B    bytes 1..24 = R,G,B x LEDs 8-15; COMMITS the frame, feeds the
//                      watchdog, increments the frame counter
//   0x03 OLED_LINE     byte 1 = line 0-3, byte 2 = reserved(0),
//                      bytes 3..23 = 21 ASCII chars (space padded)
//   0x04 LED_CHUNK     byte 1 = offset, byte 2 = count (<= 9), byte 3 = commit,
//                      bytes 4.. = R,G,B x count. commit=1 does exactly what
//                      LED_BANK_B does: publish led_pending -> led_live,
//                      frame_count++, last_frame_ms = now (feeds the watchdog).
//                      A strict SUPERSET: 0x01/0x02 stay alive verbatim, so the
//                      KB16 needs NO reflash. The CV11 implements only 0x04.
//   0x7C BOOTLOADER    bytes 1-4 = 'B','O','O','T' magic, else ignored -> bootloader_jump()
//   0x7D STATUS        no payload -> STATUS reply
//   0x7E PING          -> reply 7E 'T' 'U' 'N' 'L' <proto> <geometry>
//   0x7F ECHO          echoed verbatim
//
// Pad -> host
//   0x10 EV_KEY        byte 1 = LAYOUT arg index (0..TUNL_ARG_COUNT-1; kb16 row*5+col,
//                      cv11 a plain column index), byte 2 = 1 down / 0 up
//   0x11 EV_ENC        byte 1 = encoder index (0..TUNL_ENC_COUNT-1), byte 2 = 1 CW / 0 CCW
//   0x7D STATUS reply  byte 1 = proto, bytes 2-3 = frame counter LE u16,
//                      byte 4 = seconds since the last frame commit (saturate 255),
//                      byte 5 = 1 host-live / 0 watchdog-fallback,
//                      byte 6 = OLED checksum on a pad WITH a screen (additive u8 over
//                      the 4x21 buffer), LED-framebuffer checksum on one without
//   0x7E PING reply    bytes 1-4 = 'T','U','N','L', byte 5 = proto, and the pad's own
//                      geometry: byte 6 led_count, byte 7 arg_count, byte 8 enc_count,
//                      byte 9 flags (bit 0 = OLED present). A protocol-0x02 pad leaves
//                      bytes 6-9 as zero padding and the host assumes the KB16 shape.
//   0xFF UNHANDLED     byte 1 = offending cmd
//
// No unsolicited HELLO: the daemon's 1 s LED_BANK_B keepalive re-frames a rebooted pad.
//
// Design: the TUNLstack macropad phase 1 design (2026-08-14)
// Plan:   the macropad phase 1 plan (2026-08-14, Task 2)

#pragma once

#include <stdint.h>

// -- BOARD GEOMETRY IS NOT WIRE FRAMING -------------------------------------
//
// TUNL_PROTOCOL_V and the six geometry constants used to live here and were
// cross-pinned against protocol.py's HEADER_CONSTANTS. They cannot: one header
// serves TWO boards now (doio/kb16 16 LEDs / 19 args / 3 encoders / proto 0x02,
// ymdk/cv11 11 / 11 / 1 / proto 0x03), and a single set-equality pin can only
// ever describe one of them. Each keymap's own config.h declares its numbers;
// this header carries the ids, magics and lengths BOTH boards share.
//
// A missing one is a silent wrong-LED-order blit, so fail loudly instead:
#if !defined(TUNL_PROTOCOL_V) || !defined(TUNL_LED_COUNT) || \
    !defined(TUNL_ARG_COUNT) || !defined(TUNL_ENC_COUNT)
#    error "keymap config.h must define TUNL_PROTOCOL_V, TUNL_LED_COUNT, TUNL_ARG_COUNT and TUNL_ENC_COUNT before this header"
#endif

// ── wire framing ────────────────────────────────────────────────────────────
#define TUNL_REPORT_LEN     0x20   // 32 bytes on the wire
#define TUNL_REPORT_ID      0x00   // leading byte the host prepends on writes

// ── host -> pad commands ────────────────────────────────────────────────────
#define TUNL_CMD_LED_A      0x01
#define TUNL_CMD_LED_B      0x02   // commit + watchdog feed + frame counter
#define TUNL_CMD_OLED_LINE  0x03
#define TUNL_CMD_LED_CHUNK  0x04   // offset/count/commit blit - carries ANY LED count
#define TUNL_LED_CHUNK_MAX  0x09   // 9 RGB triples per report (bytes 4..30)
#define TUNL_CMD_BOOTLOADER 0x7C
#define TUNL_CMD_STATUS     0x7D
#define TUNL_CMD_PING       0x7E
#define TUNL_CMD_ECHO       0x7F

// ── pad -> host events ──────────────────────────────────────────────────────
#define TUNL_EV_KEY         0x10
#define TUNL_EV_ENC         0x11
#define TUNL_EV_STATUS      0x7D   // the STATUS reply reuses the command id
#define TUNL_EV_UNHANDLED   0xFF

// ── protocol / behaviour ────────────────────────────────────────────────────
// TUNL_PROTOCOL_V lives in the keymap's config.h — see the block at the top.
#define TUNL_WATCHDOG_MS    0xBB8  // 3000 ms without a frame commit -> idle fallback

// ── BOOTLOADER magic: 'B','O','O','T' ───────────────────────────────────────
#define TUNL_BOOT_MAGIC_0   0x42
#define TUNL_BOOT_MAGIC_1   0x4F
#define TUNL_BOOT_MAGIC_2   0x4F
#define TUNL_BOOT_MAGIC_3   0x54

// ── PING reply magic: 'T','U','N','L' ───────────────────────────────────────
#define TUNL_PING_MAGIC_0   0x54
#define TUNL_PING_MAGIC_1   0x55
#define TUNL_PING_MAGIC_2   0x4E
#define TUNL_PING_MAGIC_3   0x4C

// Payload offsets inside the 32-byte report (kept as comments, not defines, so the
// cross-pin stays a clean constant-set comparison):
//   LED banks   : byte 1 .. 24  = R,G,B x TUNL_LEDS_PER_BANK
//   LED_CHUNK   : byte 1 = offset, byte 2 = count, byte 3 = commit,
//                 bytes 4 .. 30 = R,G,B x count (count <= TUNL_LED_CHUNK_MAX)
//   OLED_LINE   : byte 1 = line, byte 2 = reserved, bytes 3 .. 23 = TUNL_OLED_COLS chars

// Additive-u8 checksum over the OLED buffer - the exact mirror of
// tools/macropad/protocol.py::oled_sum(). The buffer is initialised to spaces, so an
// untouched pad reports 0x80 (84 * 0x20 truncated to u8). The daemon compares this
// against its own render to prove the pad is showing OUR frame.
//
// Guarded: a screenless board declares no TUNL_OLED_COLS, and an unguarded signature
// naming it would fail to even PARSE there.
#ifdef TUNL_OLED_COLS
static inline uint8_t tunl_oled_sum(const char buf[TUNL_OLED_LINES][TUNL_OLED_COLS]) {
    uint8_t sum = 0;
    for (uint8_t line = 0; line < TUNL_OLED_LINES; line++) {
        for (uint8_t col = 0; col < TUNL_OLED_COLS; col++) {
            sum = (uint8_t)(sum + (uint8_t)buf[line][col]);
        }
    }
    return sum;
}
#endif

// Additive-u8 checksum over the live LED buffer - the exact mirror of
// tools/macropad/protocol.py::led_sum(). On a screenless pad this is what keeps
// --verify a REAL proof: without it the check degrades to "frames advancing +
// host_live", which cannot catch a wrong-LED-order blit.
static inline uint8_t tunl_led_sum(const uint8_t buf[TUNL_LED_COUNT][3]) {
    uint8_t sum = 0;
    for (uint8_t i = 0; i < TUNL_LED_COUNT; i++) {
        for (uint8_t c = 0; c < 3; c++) {
            sum = (uint8_t)(sum + buf[i][c]);
        }
    }
    return sum;
}
