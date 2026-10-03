# TUNLstack macropad — build options for the `tunl` keymap.
#
# ENCODER_MAP_ENABLE is DELIBERATELY ABSENT (it was `yes` in the Phase-0 bring-up).
# With it set, quantum/encoder.c routes each detent through the keymap's
# encoder_map[] table via action_exec() and NEVER calls encoder_update_kb/_user, so
# the pad could not report detents to the host. Without it, encoder_update_user()
# sees every detent, emits EV_ENC, and returns false — the `false` is load-bearing:
# the weak encoder_update_kb() falls through to tap_code_delay(KC_VOLU/KC_VOLD).
# Re-adding this line silently kills the knobs' host reporting.

# Raw HID is the entire control channel: LED/OLED frames in, key + encoder edges out.
RAW_ENABLE = yes

# ---------------------------------------------------------------------------
# Dirty-gated ws2812 flush (2026-08-27).
#
# rgb_matrix has no dirty tracking: rgb_task_flush() calls the driver's flush()
# every cycle and the stock ws2812 driver bit-bangs all 16 LEDs whether or not a
# byte moved (rgb_matrix.c:399-409). On this APM32F103 clone a marginal-timing
# send occasionally corrupts a pixel, and on a STATIC frame that corruption then
# persists until something else happens to redraw. Fewer sends = fewer chances to
# corrupt; a redundant repeat of the sends we DO make = self-healing.
#
# `custom` is the sanctioned seam for that: it makes rgb_matrix_drivers.c compile
# no driver of its own and link against a `rgb_matrix_driver` we provide, which is
# exactly what keyboards/rgbkb/pan/pan.c:17-22 and
# keyboards/kprepublic/bm60hsrgb/rev2/rev2.c:102-138 do in-tree. The wrapper in
# keymap.c still delegates to the real ws2812_* functions.
#
# WS2812_DRIVER is deliberately left unset so it keeps its `?= bitbang` default
# (common_features.mk:980) — `custom` here selects the RGB MATRIX driver, not the
# ws2812 transport. WS2812_DRIVER_REQUIRED = yes is what pulls ws2812.c +
# ws2812_bitbang.c into SRC and emits -DWS2812_BITBANG; without it the
# RGB_MATRIX_DRIVER = ws2812 branch that normally sets it (common_features.mk:568)
# no longer fires and the ws2812_* symbols would not exist to link against.
#
# Ordering is what makes the plain `=` safe: build_keyboard.mk:143-146 includes
# the data-driven info_rules.mk (which sets `RGB_MATRIX_DRIVER ?= ws2812` from
# keyboard.json) BEFORE this file, and common_features.mk only reads the variable
# later at line 494 — so this assignment is the one that survives.
RGB_MATRIX_DRIVER = custom
WS2812_DRIVER_REQUIRED = yes

# BOOTMAGIC is intentionally NOT disabled here — keyboard.json sets it, and it is the
# hardware recovery path (hold the top-left grid key while plugging in to reach DFU
# when a bad flash leaves the 0x7C command unreachable).
