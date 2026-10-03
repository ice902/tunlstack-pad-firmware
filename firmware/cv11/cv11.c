// SPDX-License-Identifier: BSD-2-Clause
#include QMK_KEYBOARD_H
#include <ch.h>
#include "print.h"
#include "timer.h"

/*
 * DAPBoot enters DFU mode when *0x20004000 == 0x544F4F42 ("BOOT").
 * Any other value causes DAPBoot to boot the app. SRAM survives NVIC_SystemReset.
 * DAPBoot drives D+ low itself, so no need to do it here.
 *
 * ⚠ 0x20004000 IS UNRESERVED. .bss ends at 0x200022d8 and the magic word sits
 * ~7.5 KB above it in the heap/stack region, with nothing in
 * ld/STM32F103xB_dapboot.ld reserving it. It is safe only because this function
 * writes and immediately resets. A future stack-size bump could quietly reach it.
 *
 * ⚠ THIS IS ONE OF ONLY TWO ROUTES INTO DFU. The other is bootmagic
 * (config.h BOOTMAGIC_ROW/COLUMN 0 = hold the knob click while plugging in).
 * There is NO physical BOOT button. Killing both leaves SWD-only rescue.
 */
void bootloader_jump(void) {
    *((volatile uint32_t *)0x20004000) = 0x544F4F42;  /* "BOOT" - DAPBoot DFU magic */
    NVIC_SystemReset();
}
