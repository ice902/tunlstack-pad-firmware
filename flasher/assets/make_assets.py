"""Draw the flasher's pictures: the two "hold this while you plug in" diagrams
and the program icon.

    python flasher/assets/make_assets.py

Needs Pillow (a developer tool only: the flasher itself reads the PNGs with
tkinter and never imports Pillow). The PNGs are committed; run this again only
to change them.

Writes, next to this file:
    kb16-hold.png  kb16-hold@1.5x.png  kb16-hold@2x.png
    cv11-hold.png  cv11-hold@1.5x.png  cv11-hold@2x.png
    icon.png       (the window icon, 64 x 64)
    flasher.ico    (the program icon, 16 to 256 pixels)

Each diagram is the pad seen from above, USB cable at the back edge, with the
key (KB16: the top-left key) or the knob (CV11) to hold lit in TUNLstack's ice
blue. Shapes are drawn 4x larger and scaled down, so edges stay smooth. Text
uses Segoe UI when Windows has it, otherwise Pillow's built-in font.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent

BASE_W, BASE_H = 248, 200          # the 1x picture, in pixels at 96 DPI
SCALES = ((1.0, ""), (1.5, "@1.5x"), (2.0, "@2x"))
SS = 4                             # supersampling factor

CARD = (22, 33, 49, 255)           # the picture's own rounded card
BODY = (230, 234, 240, 255)        # the pad's white case
BODY_EDGE = (174, 184, 196, 255)
SHADOW = (12, 18, 28, 255)
CAP_SIDE = (196, 204, 214, 255)
CAP_TOP = (246, 248, 251, 255)
DARK_SIDE = (55, 63, 76, 255)
DARK_TOP = (88, 97, 112, 255)
KNOB = (43, 52, 66, 255)
KNOB_RIM = (78, 88, 104, 255)
CHROME = (196, 203, 212, 255)
CHROME_RIM = (150, 159, 171, 255)
SCREEN = (15, 21, 31, 255)
ICE = (56, 189, 248, 255)
ICE_DEEP = (14, 116, 144, 255)
CABLE = (148, 160, 176, 255)
TEXT = (226, 232, 240, 255)
MUTED = (148, 163, 184, 255)


def _font(px: float, bold: bool = False) -> ImageFont.ImageFont:
    windir = os.environ.get("WINDIR")
    if windir:
        names = ("seguisb.ttf", "segoeuib.ttf") if bold else ("segoeui.ttf",)
        for name in names:
            path = Path(windir) / "Fonts" / name
            if path.is_file():
                return ImageFont.truetype(str(path), int(round(px)))
    return ImageFont.load_default(size=int(round(px)))


class Canvas:
    """A supersampled RGBA drawing in "design pixels" (the 1x picture's pixels)."""

    def __init__(self, w: int, h: int, scale: float) -> None:
        self.k = scale * SS
        self.size = (int(round(w * scale)), int(round(h * scale)))
        self.img = Image.new("RGBA", (int(round(w * self.k)), int(round(h * self.k))), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.img)

    def p(self, v: float) -> float:
        return v * self.k

    def box(self, x0: float, y0: float, x1: float, y1: float):
        return [self.p(x0), self.p(y0), self.p(x1), self.p(y1)]

    def rrect(self, x0, y0, x1, y1, r, fill=None, outline=None, width=0.0):
        self.d.rounded_rectangle(self.box(x0, y0, x1, y1), radius=self.p(r), fill=fill,
                                 outline=outline, width=max(1, int(round(self.p(width))))
                                 if outline else 0)

    def circle(self, cx, cy, r, fill=None, outline=None, width=0.0):
        self.d.ellipse(self.box(cx - r, cy - r, cx + r, cy + r), fill=fill, outline=outline,
                       width=max(1, int(round(self.p(width)))) if outline else 0)

    def line(self, pts, fill, width):
        self.d.line([(self.p(x), self.p(y)) for x, y in pts], fill=fill,
                    width=max(1, int(round(self.p(width)))), joint="curve")

    def poly(self, pts, fill):
        self.d.polygon([(self.p(x), self.p(y)) for x, y in pts], fill=fill)

    def text(self, cx, y, s, px, fill, bold=False):
        font = _font(self.p(px), bold)
        w = self.d.textlength(s, font=font)
        self.d.text((self.p(cx) - w / 2, self.p(y)), s, font=font, fill=fill)

    def done(self) -> Image.Image:
        return self.img.resize(self.size, Image.LANCZOS)


def _keycap(c: Canvas, x, y, u, lit=False, dark=False):
    gap = 0.07 * u
    side = ICE_DEEP if lit else (DARK_SIDE if dark else CAP_SIDE)
    top = ICE if lit else (DARK_TOP if dark else CAP_TOP)
    c.rrect(x + gap, y + gap, x + u - gap, y + u - gap, 0.14 * u, fill=side)
    c.rrect(x + 0.17 * u, y + 0.12 * u, x + u - 0.17 * u, y + u - 0.24 * u, 0.1 * u, fill=top)


def _knob(c: Canvas, cx, cy, r, lit=False, chrome=False):
    if lit:
        c.circle(cx, cy, r, fill=ICE_DEEP)
        c.circle(cx, cy - r * 0.06, r * 0.8, fill=ICE)
        return
    rim, face = (CHROME_RIM, CHROME) if chrome else (KNOB_RIM, KNOB)
    c.circle(cx, cy, r, fill=rim)
    c.circle(cx, cy - r * 0.06, r * 0.84, fill=face)
    c.line([(cx, cy - r * 0.7), (cx, cy - r * 0.45)], fill=rim, width=max(0.8, r * 0.08))


def _mix(a, b, t: float):
    """``a`` laid over ``b`` at opacity ``t`` (both opaque): no see-through pixels."""
    return tuple(int(round(a[i] * t + b[i] * (1.0 - t))) for i in range(3)) + (255,)


def _ring_round(c: Canvas, cx, cy, r):
    """Two rings around a knob: "press here"."""
    c.circle(cx, cy, r + 4.0, outline=ICE, width=1.8)
    c.circle(cx, cy, r + 8.5, outline=_mix(ICE, BODY, 0.45), width=1.4)


def _ring_square(c: Canvas, x, y, u):
    """A ring around one key cell: "this one"."""
    c.rrect(x - 1.5, y - 1.5, x + u + 1.5, y + u + 1.5, 0.22 * u, outline=ICE, width=1.8)


def _press_arrow(c: Canvas, cx, top, tip):
    """An arrow pointing down onto the thing to hold."""
    c.line([(cx, top), (cx, tip - 5.0)], fill=ICE, width=2.4)
    c.poly([(cx - 5.0, tip - 6.5), (cx + 5.0, tip - 6.5), (cx, tip)], fill=ICE)


def _pad_body(c: Canvas, x0, y0, x1, y1, r):
    c.rrect(x0 + 1.5, y0 + 3.0, x1 + 1.5, y1 + 3.0, r, fill=SHADOW)
    c.rrect(x0, y0, x1, y1, r, fill=BODY, outline=BODY_EDGE, width=1.0)


def _cable(c: Canvas, x, pad_top):
    """The USB cable coming in at the back edge, with an arrow: plug it in."""
    c.line([(x, 0.0), (x, pad_top - 9.0)], fill=CABLE, width=3.0)
    c.rrect(x - 5.5, pad_top - 11.0, x + 5.5, pad_top - 1.0, 1.6, fill=CABLE)
    c.rrect(x - 3.5, pad_top - 1.5, x + 3.5, pad_top + 1.0, 0.8, fill=MUTED)
    # "plug in" arrow beside the plug
    ax = x + 13.0
    c.line([(ax, pad_top - 24.0), (ax, pad_top - 9.0)], fill=MUTED, width=1.6)
    c.poly([(ax - 3.5, pad_top - 10.0), (ax + 3.5, pad_top - 10.0), (ax, pad_top - 5.0)],
           fill=MUTED)


def _card(c: Canvas, w, h):
    c.rrect(0, 0, w, h, 12.0, fill=CARD)


def draw_kb16(scale: float) -> Image.Image:
    c = Canvas(BASE_W, BASE_H, scale)
    _card(c, BASE_W, BASE_H)
    u = 25.0
    m = 0.35 * u
    pw, ph = 7.25 * u, 4.7 * u
    x0 = (BASE_W - pw) / 2.0
    y0 = 38.0
    _cable(c, x0 + pw * 0.5, y0)
    _pad_body(c, x0, y0, x0 + pw, y0 + ph, 0.3 * u)
    gx, gy = x0 + m, y0 + m
    for row in range(4):
        for col in range(4):
            _keycap(c, gx + col * u, gy + row * u, u, lit=(row == 0 and col == 0),
                    dark=(row == 3))
    # right side: two small knobs at the back, the screen, the big knob in front
    rx = x0 + 4.6 * u
    _knob(c, rx + 0.62 * u, y0 + 0.95 * u, 0.4 * u)
    _knob(c, rx + 1.78 * u, y0 + 0.95 * u, 0.4 * u)
    c.rrect(rx + 0.95 * u, y0 + 1.85 * u, rx + 2.3 * u, y0 + 2.62 * u, 0.06 * u, fill=SCREEN,
            outline=BODY_EDGE, width=0.8)
    _knob(c, rx + 0.78 * u, y0 + 3.42 * u, 0.84 * u)
    # the key to hold: top-left
    _ring_square(c, gx, gy, u)
    _press_arrow(c, gx + 0.5 * u, y0 - 24.0, gy - 3.0)
    c.text(BASE_W / 2.0, 168.0, "Hold while plugging in", 15.0, TEXT, bold=True)
    return c.done()


def draw_cv11(scale: float) -> Image.Image:
    c = Canvas(BASE_W, BASE_H, scale)
    _card(c, BASE_W, BASE_H)
    u = 25.0
    m = 0.35 * u
    pw, ph = 3.0 * u + 2 * m, 4.0 * u + 2 * m + 0.1 * u
    x0 = (BASE_W - pw) / 2.0
    y0 = 38.0
    _cable(c, x0 + pw * 0.5, y0)
    _pad_body(c, x0, y0, x0 + pw, y0 + ph, 0.3 * u)
    gx, gy = x0 + m, y0 + m
    # back row: the knob over the left column, one dark key over the right one
    kx, ky = gx + 0.5 * u, gy + 0.5 * u
    _knob(c, kx, ky, 0.38 * u, lit=True)
    _keycap(c, gx + 2 * u, gy, u, dark=True)
    for row in range(3):
        for col in range(3):
            _keycap(c, gx + col * u, gy + (row + 1.1) * u, u)
    _ring_round(c, kx, ky, 0.38 * u)
    _press_arrow(c, kx, y0 - 24.0, ky - 0.38 * u - 4.0)
    c.text(BASE_W / 2.0, 168.0, "Press and hold while plugging in", 15.0, TEXT, bold=True)
    return c.done()


def draw_icon(px: int) -> Image.Image:
    """A small pad: four keys, one lit."""
    c = Canvas(64, 64, px / 64.0)
    c.rrect(2, 2, 62, 62, 13, fill=CARD)
    c.rrect(9, 9, 55, 55, 8, fill=BODY)
    for row in range(2):
        for col in range(2):
            x, y = 13 + col * 20, 13 + row * 20
            lit = row == 0 and col == 0
            c.rrect(x, y, x + 18, y + 18, 4, fill=ICE_DEEP if lit else CAP_SIDE)
            c.rrect(x + 2.5, y + 2, x + 15.5, y + 14, 3, fill=ICE if lit else CAP_TOP)
    return c.done()


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    written = []
    for name, draw in (("kb16-hold", draw_kb16), ("cv11-hold", draw_cv11)):
        for scale, suffix in SCALES:
            path = HERE / ("%s%s.png" % (name, suffix))
            draw(scale).save(path, optimize=True)
            written.append(path)
    icon = HERE / "icon.png"
    draw_icon(64).save(icon, optimize=True)
    written.append(icon)
    ico = HERE / "flasher.ico"
    sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
    big = draw_icon(256)
    big.save(ico, sizes=[(s, s) for s in sizes],
             append_images=[draw_icon(s) for s in sizes if s != 256])
    written.append(ico)
    for path in written:
        print(path.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
