"""Generate "Orbi", the Antigravity pet, as a Codex-v2-style sprite atlas.

Orbi is an original pixel-art character for Clawdmeter (MIT, like the rest of
the code): a little floating orb with an orbit ring, stubby hovering hands and
an antenna star. It hovers above its shadow — it's the antigravity one.

Output: assets/pets/antigravity/spritesheet.png — 8 columns x 11 rows of
192x208 cells (drawn on a 48x52 grid, scaled 4x nearest-neighbour), the same
layout Codex pets use, so one player handles both:

  0 idle · 1 running-right · 2 running-left · 3 waving · 4 jumping · 5 failed
  6 waiting · 7 running (working) · 8 review · 9-10 sixteen look directions

Run:  python tools/make_antigravity_pet.py   (needs Pillow; dev-time only)
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image

GW, GH = 48, 52          # drawing grid per cell
SCALE = 4                # -> 192 x 208
COLS, ROWS = 8, 11

OUTLINE = (38, 28, 92, 255)
BODY = (124, 108, 255, 255)
BODY_LT = (176, 166, 255, 255)
BODY_HI = (226, 222, 255, 255)
BODY_DK = (86, 68, 212, 255)
RING = (86, 226, 236, 255)
RING_DK = (38, 150, 178, 255)
RING_HI = (230, 255, 255, 255)
STAR = (255, 214, 92, 255)
STAR_DK = (232, 150, 40, 255)
EYE = (255, 255, 255, 255)
PUPIL = (28, 22, 64, 255)
CHEEK = (255, 138, 186, 255)
SHADOW = (20, 16, 50, 70)
SWEAT = (120, 200, 255, 255)
WHITE = (255, 255, 255, 255)
SPARK = (255, 244, 170, 255)


class Canvas:
    def __init__(self) -> None:
        self.im = Image.new("RGBA", (GW, GH), (0, 0, 0, 0))
        self.px = self.im.load()

    def put(self, x: float, y: float, c) -> None:
        x, y = int(round(x)), int(round(y))
        if 0 <= x < GW and 0 <= y < GH:
            self.px[x, y] = c

    def blend(self, x: int, y: int, c) -> None:
        if 0 <= x < GW and 0 <= y < GH:
            r, g, b, a = self.px[x, y]
            na = c[3] / 255
            self.px[x, y] = (int(r * (1 - na) + c[0] * na), int(g * (1 - na) + c[1] * na),
                             int(b * (1 - na) + c[2] * na), max(a, c[3]))

    def rect(self, x0, y0, x1, y1, c) -> None:
        for y in range(int(y0), int(y1) + 1):
            for x in range(int(x0), int(x1) + 1):
                self.put(x, y, c)


def _ellipse_pixels(cx, cy, rx, ry):
    for y in range(int(cy - ry - 1), int(cy + ry + 2)):
        for x in range(int(cx - rx - 1), int(cx + rx + 2)):
            dx, dy = (x + 0.5 - cx) / rx, (y + 0.5 - cy) / ry
            if dx * dx + dy * dy <= 1.0:
                yield x, y, dx, dy


def draw_shadow(cv: Canvas, cx: float, lift: float) -> None:
    w = max(5.0, 12.0 - lift * 0.55)
    for x, y, _, _ in _ellipse_pixels(cx, 47.5, w, 1.6):
        cv.blend(x, y, SHADOW)


def draw_ring(cv: Canvas, cx, cy, phase: float, front: bool, tilt: float = 0.0,
              spin: bool = False) -> None:
    rx, ry = 19.5, 5.0
    steps = 220
    for i in range(steps):
        a = 2 * math.pi * i / steps
        x = cx + rx * math.cos(a)
        y = cy + ry * math.sin(a) + tilt * math.cos(a)
        is_front = math.sin(a) > 0
        if is_front != front:
            continue
        col = RING if is_front else RING_DK
        if spin:
            d = (a - phase) % (2 * math.pi)
            if d < 0.5:
                col = RING_HI
            elif d < 1.0:
                col = RING
        cv.put(x, y, col)
        # 2px thick ring, with an outline under it
        cv.put(x, y + 1, OUTLINE if is_front else RING_DK)


def draw_body(cv: Canvas, cx, cy, sx=1.0, sy=1.0, grey: float = 0.0) -> None:
    rx, ry = 13.0 * sx, 13.0 * sy
    inside = set()
    for x, y, dx, dy in _ellipse_pixels(cx, cy, rx, ry):
        inside.add((x, y))
    # outline
    for x, y in list(inside):
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if (nx, ny) not in inside:
                cv.put(nx, ny, OUTLINE)
    for x, y in inside:
        dx, dy = (x + 0.5 - cx) / rx, (y + 0.5 - cy) / ry
        light = -dx * 0.55 - dy * 0.75
        rim = dx * dx + dy * dy
        if light > 0.62 and rim > 0.25:
            c = BODY_HI
        elif light > 0.25:
            c = BODY_LT
        elif light < -0.55 or rim > 0.86 and light < 0.1:
            c = BODY_DK
        else:
            c = BODY
        if grey:
            g = int(0.3 * c[0] + 0.59 * c[1] + 0.11 * c[2])
            c = tuple(int(c[i] * (1 - grey) + g * grey) for i in range(3)) + (255,)
        cv.put(x, y, c)
    # sparkle highlight
    cv.put(cx - 7 * sx, cy - 8 * sy, WHITE)
    cv.put(cx - 8 * sx, cy - 7 * sy, WHITE)


def draw_eyes(cv: Canvas, cx, cy, mode="open", look=(0.0, 0.0)) -> None:
    lx, ly = look
    for side in (-1, 1):
        ex = cx + side * 4.5 + lx * 1.2
        ey = cy - 1 + ly * 1.2
        if mode == "blink":
            cv.rect(ex - 1, ey + 1, ex + 1, ey + 1, PUPIL)
        elif mode == "happy":
            cv.put(ex - 1, ey + 1, PUPIL); cv.put(ex, ey, PUPIL); cv.put(ex + 1, ey + 1, PUPIL)
        elif mode == "x":
            for d in (-1, 0, 1):
                cv.put(ex + d, ey + d, PUPIL); cv.put(ex + d, ey - d, PUPIL)
        elif mode == "focus":
            cv.rect(ex - 1, ey, ex + 1, ey + 1, EYE)
            cv.rect(ex - 1 + (1 if side < 0 else 0), ey, ex + (1 if side < 0 else 0), ey + 1, PUPIL)
            cv.rect(ex - 1, ey - 1, ex + 1, ey - 1, OUTLINE)
        else:
            cv.rect(ex - 1, ey - 2, ex + 1, ey + 1, EYE)
            px = ex + (1 if lx > 0.35 else -1 if lx < -0.35 else 0)
            py = ey + (1 if ly > 0.35 else -1 if ly < -0.35 else 0)
            cv.rect(px - 0.5, py - 0.5, px, py + 0.5, PUPIL)
    # cheeks + mouth
    if mode not in ("x",):
        cv.put(cx - 8 + lx, cy + 3 + ly, CHEEK); cv.put(cx + 8 + lx, cy + 3 + ly, CHEEK)
    if mode == "x":
        cv.rect(cx - 1 + lx, cy + 4, cx + 1 + lx, cy + 4, PUPIL)
    elif mode == "happy":
        cv.put(cx - 1 + lx, cy + 3 + ly, PUPIL); cv.put(cx + lx, cy + 4 + ly, PUPIL)
        cv.put(cx + 1 + lx, cy + 3 + ly, PUPIL)
    else:
        cv.put(cx + lx, cy + 3 + ly, PUPIL)


def draw_hand(cv: Canvas, x, y) -> None:
    for dx, dy in ((0, 0), (1, 0), (0, 1), (1, 1)):
        cv.put(x + dx, y + dy, BODY_LT)
    for dx, dy in ((-1, 0), (-1, 1), (2, 0), (2, 1), (0, -1), (1, -1), (0, 2), (1, 2)):
        cv.put(x + dx, y + dy, OUTLINE)


def draw_antenna(cv: Canvas, cx, top, lean=0.0, twinkle=0) -> None:
    for i in range(1, 5):
        cv.put(cx + lean * i / 4, top - i, OUTLINE)
    sx, sy = cx + lean, top - 6
    cv.rect(sx - 1, sy - 1, sx + 1, sy + 1, STAR)
    cv.put(sx, sy - 2, STAR); cv.put(sx, sy + 2, STAR_DK)
    cv.put(sx - 2, sy, STAR); cv.put(sx + 2, sy, STAR_DK)
    if twinkle:
        cv.put(sx, sy - 3, SPARK); cv.put(sx + 3, sy, SPARK)
        cv.put(sx - 3, sy, SPARK); cv.put(sx, sy + 3, SPARK)
    cv.put(sx, sy, WHITE)


def frame(*, bob=0.0, dx=0.0, sx=1.0, sy=1.0, eyes="open", look=(0.0, 0.0),
          hands=((-17, 4), (15, 4)), ring_phase=0.0, spin=False, tilt=0.0,
          lean=0.0, twinkle=0, grey=0.0, extras=()) -> Image.Image:
    cv = Canvas()
    cx, cy = 24 + dx, 26 + bob
    draw_shadow(cv, 24 + dx, -bob + 4)
    draw_ring(cv, cx, cy + 2, ring_phase, front=False, tilt=tilt, spin=spin)
    draw_antenna(cv, cx, cy - 13 * sy, lean, twinkle)
    draw_body(cv, cx, cy, sx, sy, grey)
    draw_eyes(cv, cx, cy, eyes, look)
    draw_ring(cv, cx, cy + 2, ring_phase, front=True, tilt=tilt, spin=spin)
    for hx, hy in hands:
        draw_hand(cv, cx + hx, cy + hy)
    for kind, x, y in extras:
        if kind == "spark":
            cv.put(x, y, SPARK); cv.put(x - 1, y, SPARK); cv.put(x + 1, y, SPARK)
            cv.put(x, y - 1, SPARK); cv.put(x, y + 1, SPARK); cv.put(x, y, WHITE)
        elif kind == "dot":
            cv.put(x, y, SPARK)
        elif kind == "sweat":
            cv.put(x, y, SWEAT); cv.put(x, y + 1, SWEAT); cv.put(x - 1, y + 1, SWEAT)
            cv.put(x, y + 2, SWEAT); cv.put(x - 1, y + 2, OUTLINE)
        elif kind == "speed":
            cv.rect(x, y, x + 3, y, RING_DK)
        elif kind == "q":   # question mark
            for px, py in ((0, 0), (1, -1), (2, -1), (3, 0), (3, 1), (2, 2), (1, 3), (1, 5)):
                cv.put(x + px, y + py, WHITE)
                cv.put(x + px + 1, y + py + 1, OUTLINE)
        elif kind == "dots":
            for i in range(int(y)):
                cv.rect(x + i * 3, 4, x + i * 3 + 1, 5, WHITE)
    return cv.im


def mirror(im: Image.Image) -> Image.Image:
    return im.transpose(Image.FLIP_LEFT_RIGHT)


def build_rows() -> list[list[Image.Image]]:
    rows: list[list[Image.Image]] = []
    # 0 idle: gentle hover + a blink
    bobs = [0, -1, -2, -2, -1, 0]
    rows.append([frame(bob=b, eyes="blink" if i == 3 else "open",
                       hands=((-17, 4 + (i % 2)), (15, 4 + ((i + 1) % 2))),
                       ring_phase=i * 0.5, twinkle=i == 1) for i, b in enumerate(bobs)])
    # 1 running-right: lean forward, speed lines, bobbing hands
    rr = []
    for i in range(8):
        b = [-1, -3, -4, -3, -1, -3, -4, -3][i]
        rr.append(frame(bob=b, dx=2, look=(1, 0), lean=2, tilt=1.5,
                        hands=((-18, 6 + (i % 2) * 2), (14, 2 + ((i + 1) % 2) * 2)),
                        ring_phase=i * 0.8, spin=True,
                        extras=[("speed", 2, 22 + (i % 3) * 4), ("speed", 4, 31 - (i % 2) * 3)]))
    rows.append(rr)
    rows.append([mirror(f) for f in rr])
    # 3 waving
    rows.append([frame(bob=-1, eyes="happy", hands=((-17, 4), h), twinkle=i % 2)
                 for i, h in enumerate([(15, 2), (16, -6), (17, -10), (16, -6)])])
    # 4 jumping: anticipate, lift, peak, descend, settle
    rows.append([
        frame(bob=2, sx=1.1, sy=0.88, eyes="blink", hands=((-18, 6), (16, 6))),
        frame(bob=-6, sx=0.92, sy=1.08, hands=((-17, -2), (15, -2))),
        frame(bob=-11, eyes="happy", hands=((-18, -6), (16, -6)), twinkle=1,
              extras=[("spark", 8, 10), ("spark", 40, 14)]),
        frame(bob=-5, hands=((-17, 0), (15, 0))),
        frame(bob=1, sx=1.06, sy=0.94, eyes="happy", hands=((-17, 5), (15, 5))),
    ])
    # 5 failed: dizzy, sinks, greys out, ring slips
    fl = []
    for i in range(8):
        k = i / 7
        fl.append(frame(bob=2 + k * 4, sx=1 + k * 0.06, sy=1 - k * 0.08,
                        eyes="x" if i % 4 in (1, 2) else "blink",
                        look=(-1 if i % 2 else 1, 0.5), tilt=-2 - k * 2,
                        hands=((-16, 8 + k * 2), (14, 8 + k * 2)), lean=-2 * k,
                        grey=k * 0.55, extras=[("sweat", 37, 14 + i % 3)]))
    rows.append(fl)
    # 6 waiting: expectant, question mark, looking up
    rows.append([frame(bob=[-1, -2, -2, -1, 0, -1][i], look=(0.2, -1),
                       hands=((-17, 4), (15, -1 if i in (2, 3) else 2)),
                       extras=[("q", 36, 4 + (i % 2))]) for i in range(6)])
    # 7 running (working): ring spins, focused eyes, busy hands, sparks
    wk = []
    for i in range(6):
        hy = (3, 6) if i % 2 else (6, 3)
        ex = [("spark", 7 + (i * 7) % 34, 8 + (i * 5) % 9)] if i % 2 == 0 else []
        wk.append(frame(bob=[-1, -2, -1, -2, -1, -2][i], eyes="focus",
                        look=(0, 0.6), hands=((-15, hy[0] + 4), (13, hy[1] + 4)),
                        ring_phase=i * (2 * math.pi / 6), spin=True,
                        twinkle=i % 3 == 0, extras=ex))
    rows.append(wk)
    # 8 review: scanning left to right, hand at chin
    rows.append([frame(bob=-1, look=(lx, 0.6), hands=((-17, 4), (6, 9)),
                       eyes="blink" if i == 4 else "open")
                 for i, lx in enumerate([-1, -0.5, 0, 0.5, 1, 1])])
    # 9-10 look directions: 0 = up, clockwise in 22.5 degree steps
    looks = []
    for i in range(16):
        a = math.radians(i * 22.5)
        lx, ly = math.sin(a), -math.cos(a)
        looks.append(frame(dx=round(lx), bob=-1 + round(ly), look=(lx, ly),
                           lean=lx * 2, tilt=lx * 1.5))
    rows.append(looks[:8])
    rows.append(looks[8:])
    return rows


def main() -> None:
    rows = build_rows()
    cw, ch = GW * SCALE, GH * SCALE
    atlas = Image.new("RGBA", (COLS * cw, ROWS * ch), (0, 0, 0, 0))
    for r, frames in enumerate(rows):
        for c, im in enumerate(frames):
            atlas.paste(im.resize((cw, ch), Image.NEAREST), (c * cw, r * ch))
    out = Path(__file__).resolve().parent.parent / "assets" / "pets" / "antigravity"
    out.mkdir(parents=True, exist_ok=True)
    atlas.save(out / "spritesheet.png", optimize=True)
    (out / "pet.json").write_text(
        '{\n  "id": "orbi",\n  "displayName": "Orbi",\n'
        '  "description": "A little antigravity orb that hovers while it works.",\n'
        '  "spriteVersionNumber": 2,\n  "spritesheetPath": "spritesheet.png"\n}\n',
        encoding="utf-8")
    print("wrote", out / "spritesheet.png", atlas.size)


if __name__ == "__main__":
    main()
