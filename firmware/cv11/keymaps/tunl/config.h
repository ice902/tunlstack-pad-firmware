#pragma once

// -- board geometry (see firmware/tunl_protocol.h for why it lives here) -----
#define TUNL_PROTOCOL_V     0x03   // CV11 build only. The KB16 stays at 0x02.
#define TUNL_LED_COUNT      0x0B   // 11
#define TUNL_ARG_COUNT      0x0B   // 11 - a 1x11 direct scan, arg == column, no phantom
#define TUNL_ENC_COUNT      0x01   // one encoder: speed
// No TUNL_OLED_* and no TUNL_LEDS_PER_BANK: this pad has no screen and speaks
// 0x04 LED_CHUNK, not the 2x8 bank scheme.

// -- everything the LEDs need is BOARD level ---------------------------------
// ⛔ DELIBERATELY NOT COPIED from kb16/keymaps/tunl/config.h:
//    :58 WS2812_TIMING 1500, :62 WS2812_T1H 1100, :67 WS2812_TRST_US 420
//        - bit-bang wait_ns retiming, INERT under PWM+DMA;
//    :76 WS2812_LED_COUNT 16
//        - mandatory only under RGB_MATRIX_DRIVER = custom; QMK derives it on the
//          stock path;
//    :88 RGB_MATRIX_LED_FLUSH_LIMIT 20
//        - tuned against the memcmp-gated custom flush we are not using;
//    :14 OLED_LOGO_TIMEOUT, :20 OLED_TIMEOUT
//        - no OLED.
//
// ⛔ NEVER restate WEAR_LEVELING_EFL_FLASH_SIZE here. It is BOARD-OWNED
//    (cv11/config.h). A keymap value that disagrees with the board's moves the
//    emulated-EEPROM store, and on a DAPBoot-at-0x08004000 layout that lands
//    inside the application and HardFaults on first boot.
