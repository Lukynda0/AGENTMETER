"""Generate the AGENTMETER app icon (assets/icon.png + assets/icon.ico).

An original mark for the fork: a dark rounded tile with a gauge whose arc is
split into three segments — one per tracked tool (Claude, Codex, Antigravity)
— and a needle. Drawn 8x supersampled for clean edges, then downsized.

Run:  python tools/make_icon.py   (needs Pillow; dev-time only)
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

SS = 8
SIZE = 256
TILE = (13, 16, 32, 255)
TILE_EDGE = (49, 58, 87, 255)
SEGMENTS = [(204, 125, 107, 255),   # Claude — salmon
            (91, 124, 250, 255),    # Codex — blue
            (139, 124, 255, 255)]   # Antigravity — violet
NEEDLE = (236, 238, 248, 255)


def render(size: int = SIZE) -> Image.Image:
    S = size * SS
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    pad = int(S * 0.04)
    d.rounded_rectangle((pad, pad, S - pad, S - pad), radius=int(S * 0.22),
                        fill=TILE, outline=TILE_EDGE, width=int(S * 0.018))
    cx, cy = S / 2, S * 0.60
    r = S * 0.34
    w = int(S * 0.11)
    box = (cx - r, cy - r, cx + r, cy + r)
    # 200° sweep from lower-left to lower-right, split into three with gaps.
    start, sweep, gap = 170, 200, 6
    seg = (sweep - 2 * gap) / 3
    for i, col in enumerate(SEGMENTS):
        a0 = start + i * (seg + gap)
        d.arc(box, a0, a0 + seg, fill=col, width=w)
    # Rounded caps on the outer ends.
    for ang, col in ((start, SEGMENTS[0]), (start + sweep, SEGMENTS[2])):
        rad = math.radians(ang)
        mx, my = cx + (r - w / 2) * math.cos(rad), cy + (r - w / 2) * math.sin(rad)
        d.ellipse((mx - w / 2, my - w / 2, mx + w / 2, my + w / 2), fill=col)
    # Needle pointing into the Codex/Antigravity side.
    ang = math.radians(start + sweep * 0.68)
    L = r * 0.78
    tip = (cx + L * math.cos(ang), cy + L * math.sin(ang))
    nw = S * 0.035
    perp = ang + math.pi / 2
    base = [(cx + nw * math.cos(perp), cy + nw * math.sin(perp)),
            (cx - nw * math.cos(perp), cy - nw * math.sin(perp))]
    d.polygon([base[0], tip, base[1]], fill=NEEDLE)
    hub = S * 0.07
    d.ellipse((cx - hub, cy - hub, cx + hub, cy + hub), fill=NEEDLE)
    d.ellipse((cx - hub * 0.45, cy - hub * 0.45, cx + hub * 0.45, cy + hub * 0.45), fill=TILE)
    return im.resize((size, size), Image.LANCZOS)


def main() -> None:
    assets = Path(__file__).resolve().parent.parent / "assets"
    big = render(256)
    big.save(assets / "icon.png")
    big.save(assets / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                         (64, 64), (128, 128), (256, 256)])
    print("wrote", assets / "icon.png", assets / "icon.ico")


if __name__ == "__main__":
    main()
