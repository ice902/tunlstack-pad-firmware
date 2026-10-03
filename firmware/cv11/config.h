// SPDX-License-Identifier: BSD-2-Clause

// The Rotary Encoder (pin B13, defined as first key in "keyboard.json")
#define BOOTMAGIC_ROW 0
#define BOOTMAGIC_COLUMN 0

// The STM32F103C8 flash-size register lies and reports 64KB instead of the
// actual 128KB physical flash. Without this override, wear_leveling_efl reads
// the hardware register and places the backing store inside the app code,
// causing a HardFault on first boot when it erases those pages.
//
// NOTE: it seems this is not needed for QMK (which respects the
// defined flash size from the code), but it IS needed for VIAL-QMK
// (which reads the [wrong] flash size from the register).
//
// ⚠ LOAD-BEARING, BOARD-OWNED. Upstream states it in capitals
// (upstream agordon/qmk-vial-ymdk-cv11, readme.md:198 "DO NOT REMOVE THIS defintion").
// NEVER restate this at keymap level — a keymap value that disagrees with this one
// moves the emulated-EEPROM store, and on a DAPBoot-at-0x08004000 layout that lands
// inside the application.
#define WEAR_LEVELING_EFL_FLASH_SIZE (128 * 1024)


// WS2812 PWM driver via TIM4_CH4 (PB9) + DMA1_CH7 (TIM4_UP)
#define WS2812_PWM_DRIVER       PWMD4
#define WS2812_PWM_CHANNEL      4
#define WS2812_PWM_DMA_STREAM   STM32_DMA1_STREAM7
#define WS2812_PWM_DMA_CHANNEL  7
