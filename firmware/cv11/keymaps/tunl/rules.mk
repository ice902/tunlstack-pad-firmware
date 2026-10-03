# TUNLstack CV11 - build options for the `tunl` keymap.

RAW_ENABLE = yes            # the entire control channel

# ⚠ MANDATORY, not merely omitted. keyboard.json's `encoder_map` was removed, but
# state this anyway: info_rules.mk is included BEFORE this file, so a plain `=`
# here is the assignment that survives (the same mechanism
# kb16/keymaps/tunl/rules.mk:37-40 relies on). With encoder_map ON, quantum/encoder.c
# routes every detent through encoder_map[] via action_exec() and NEVER calls
# encoder_update_user - everything builds, everything flashes, --verify passes, and
# the speed knob does nothing.
ENCODER_MAP_ENABLE = no

VIA_ENABLE = no             # via.c defines raw_hid_receive() - link collision with ours
CONSOLE_ENABLE = no
MIDI_ENABLE = no

# ⛔ NOT COPIED FROM THE KB16: RGB_MATRIX_DRIVER = custom, WS2812_DRIVER_REQUIRED = yes.
# Those install the dirty-gated BIT-BANG wrapper. This board clocks the chain from
# TIM4_CH4 + DMA1 stream 7 in hardware (board config.h WS2812_PWM_*, halconf.h
# HAL_USE_PWM, mcuconf.h STM32_PWM_USE_TIM4), so the fault class that wrapper cures
# cannot occur here. The whole 2026-08-21 -> 08-27 KB16 ws2812 saga is bit-bang
# specific: carry the lesson, not the code. If the CV11 ever shows LED corruption,
# diagnose it as a PWM/DMA problem.
#
# BOOTMAGIC stays ENABLED (keyboard.json) - knob-click-while-plugging-in is one of
# only TWO recovery paths. THERE IS NO BOOT BUTTON.
