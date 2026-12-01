"""Pets for the other tools: a player for Codex-style v2 sprite atlases.

A v2 atlas is 8 columns x 11 rows of 192x208 cells (the format Codex pets
use). Rows 0-8 are animations (idle, running-right, running-left, waving,
jumping, failed, waiting, running, review) and rows 9-10 are sixteen look
directions, clockwise from straight up. Unused cells are transparent.

Pet sources:

* **Codex** — the pets that ship inside the user's installed Codex desktop
  app (read straight out of its ``app.asar`` at runtime; Clawdmeter does not
  bundle them), plus any custom pets in ``~/.codex/pets/<name>/pet.json``.
* **Antigravity** — "Orbi", Clawdmeter's own pet, bundled in
  ``assets/pets/antigravity``.

Decoding the Codex atlases needs Qt's WebP image plugin (``qwebp``), which
the PyInstaller spec keeps for this reason.
"""

from __future__ import annotations

import glob
import json
import math
import os
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QCursor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

from sprite_player import assets_root

CELL_W, CELL_H = 192, 208
COLS, ROWS = 8, 11

# row -> (name, per-frame ms, last-frame ms)
ROW_TIMING = {
    0: ("idle", None, None),
    1: ("running-right", 120, 220),
    2: ("running-left", 120, 220),
    3: ("waving", 140, 280),
    4: ("jumping", 140, 280),
    5: ("failed", 140, 240),
    6: ("waiting", 150, 260),
    7: ("running", 120, 220),
    8: ("review", 150, 280),
}
_IDLE_MS = [280, 110, 110, 140, 140, 320, 320, 320]
STATE_ROW = {v[0]: k for k, v in ROW_TIMING.items()}


@dataclass
class PetSource:
    id: str
    name: str
    kind: str            # "asar" | "file"
    path: str            # asar path or image file
    entry: str = ""      # file inside the asar


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------

_APPX_ASAR: str | None = None


def _codex_appx_asar() -> str | None:
    """The Codex Store app's app.asar. WindowsApps can't be listed without
    admin rights, but a known path inside it can be read, so ask Windows where
    the package lives (once) and remember it."""
    global _APPX_ASAR
    if _APPX_ASAR is not None:
        return _APPX_ASAR or None
    try:
        import app_settings
        cached = str(app_settings._settings().value("providers/codex_app_dir", "") or "")
    except Exception:
        cached = ""
    rel = os.path.join("app", "resources", "app.asar")
    if cached and os.path.exists(os.path.join(cached, rel)):
        _APPX_ASAR = os.path.join(cached, rel)
        return _APPX_ASAR
    loc = ""
    try:
        import subprocess
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-AppxPackage -Name OpenAI.Codex | Sort-Object Version -Descending"
             " | Select-Object -First 1).InstallLocation"],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        loc = (r.stdout or "").strip()
    except (OSError, ValueError, Exception):
        loc = ""
    if loc and os.path.exists(os.path.join(loc, rel)):
        try:
            import app_settings
            app_settings._settings().setValue("providers/codex_app_dir", loc)
        except Exception:
            pass
        _APPX_ASAR = os.path.join(loc, rel)
        return _APPX_ASAR
    _APPX_ASAR = ""
    return None


def _codex_app_asars() -> list[str]:
    pats: list[str] = []
    if sys.platform == "win32":
        appx = _codex_appx_asar()
        if appx:
            return [appx]
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        pats.append(os.path.join(pf, "WindowsApps", "OpenAI.Codex_*", "app",
                                  "resources", "app.asar"))
        la = os.environ.get("LOCALAPPDATA")
        if la:
            pats.append(os.path.join(la, "Programs", "*odex*", "resources", "app.asar"))
    elif sys.platform == "darwin":
        pats.append("/Applications/Codex.app/Contents/Resources/app.asar")
    found: list[str] = []
    for pat in pats:
        try:
            found.extend(glob.glob(pat))
        except OSError:
            pass
    # Newest install first (version is in the WindowsApps folder name).
    return sorted(set(found), key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0,
                  reverse=True)


def _asar_index(path: str) -> tuple[int, dict] | None:
    try:
        with open(path, "rb") as f:
            head = f.read(16)
            if len(head) < 16:
                return None
            _, hsize, _, jlen = struct.unpack("<IIII", head)
            header = json.loads(f.read(jlen))
        return 8 + hsize, header
    except (OSError, ValueError, struct.error):
        return None


def _asar_walk(node: dict, prefix: str = ""):
    for name, v in (node.get("files") or {}).items():
        p = f"{prefix}/{name}" if prefix else name
        if "files" in v:
            yield from _asar_walk(v, p)
        else:
            yield p, v


def _pretty(slug: str) -> str:
    return slug.replace("-", " ").title()


def codex_pets() -> list[PetSource]:
    """Every Codex pet available on this machine: custom first, then built-in."""
    out: list[PetSource] = []
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        for pj in sorted((home / "pets").glob("*/pet.json")):
            try:
                meta = json.loads(pj.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            img = pj.parent / str(meta.get("spritesheetPath") or "spritesheet.webp")
            if img.exists() and int(meta.get("spriteVersionNumber") or 1) >= 2:
                out.append(PetSource(f"custom:{meta.get('id') or pj.parent.name}",
                                     str(meta.get("displayName") or pj.parent.name),
                                     "file", str(img)))
    except OSError:
        pass
    for asar in _codex_app_asars():
        idx = _asar_index(asar)
        if idx is None:
            continue
        seen = set()
        for p, v in _asar_walk(idx[1]):
            base = p.rsplit("/", 1)[-1]
            if "-spritesheet-" not in base or not base.endswith((".webp", ".png")):
                continue
            if v.get("unpacked") or "assets/" not in p:
                continue
            slug = base.split("-spritesheet-")[0]
            if slug in seen:
                continue
            seen.add(slug)
            out.append(PetSource(slug, _pretty(slug), "asar", asar, p))
        if seen:
            break   # one Codex install is enough
    return out


def antigravity_pet() -> PetSource:
    return PetSource("orbi", "Orbi", "file",
                     str(assets_root() / "pets" / "antigravity" / "spritesheet.png"))


def _load_bytes(src: PetSource) -> bytes | None:
    try:
        if src.kind == "file":
            return Path(src.path).read_bytes()
        idx = _asar_index(src.path)
        if idx is None:
            return None
        base, header = idx
        node = header
        for part in src.entry.split("/"):
            node = (node.get("files") or {}).get(part)
            if node is None:
                return None
        with open(src.path, "rb") as f:
            f.seek(base + int(node["offset"]))
            return f.read(int(node["size"]))
    except (OSError, ValueError, KeyError):
        return None


# --------------------------------------------------------------------------
# Atlas
# --------------------------------------------------------------------------

def _cell_used(img: QImage) -> bool:
    small = img.scaled(16, 16, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    for y in range(16):
        for x in range(16):
            if ((small.pixel(x, y) >> 24) & 0xFF) > 8:
                return True
    return False


class PetAtlas:
    """Sliced frames of one v2 atlas: ``rows[row] -> [QPixmap, ...]``."""

    _cache: dict[str, "PetAtlas"] = {}

    def __init__(self, img: QImage) -> None:
        self.rows: dict[int, list[QPixmap]] = {}
        self.durations: dict[int, list[int]] = {}
        img = img.convertToFormat(QImage.Format_ARGB32)
        cw = img.width() // COLS
        ch = img.height() // ROWS if img.height() >= ROWS * 100 else img.height() // 9
        nrows = min(ROWS, img.height() // ch)
        for r in range(nrows):
            frames: list[QPixmap] = []
            for c in range(COLS):
                cell = img.copy(c * cw, r * ch, cw, ch)
                if r >= 9 or _cell_used(cell):
                    frames.append(QPixmap.fromImage(cell))
                elif frames:
                    break
            if not frames:
                continue
            self.rows[r] = frames
            if r == 0:
                self.durations[r] = [_IDLE_MS[i % len(_IDLE_MS)] for i in range(len(frames))]
            elif r in ROW_TIMING:
                _, each, last = ROW_TIMING[r]
                self.durations[r] = [each] * (len(frames) - 1) + [last]
        self.cell = QSize(cw, ch)
        self.crop = self._union_crop(img, cw, ch, nrows)

    @staticmethod
    def _union_crop(img: QImage, cw: int, ch: int, nrows: int) -> QRect:
        """Square box (in cell coordinates) holding the pet in every frame, so
        it can be drawn as large as Clawd without empty cell margins and at the
        same size whatever it is doing. Scanned on 1/4-scale cells to stay fast."""
        sw, sh = max(1, cw // 4), max(1, ch // 4)
        minx, miny, maxx, maxy = sw, sh, -1, -1
        # Only the rows the dashboard plays (idle, jumping, failed, waiting,
        # running, look-around); the sideways running rows would widen it.
        for r in (0, 4, 5, 6, 7, 9, 10):
            if r >= nrows:
                continue
            for c in range(COLS):
                cell = img.copy(c * cw, r * ch, cw, ch).scaled(
                    sw, sh, Qt.IgnoreAspectRatio, Qt.FastTransformation)
                for y in range(sh):
                    for x in range(sw):
                        if ((cell.pixel(x, y) >> 24) & 0xFF) > 16:
                            minx, miny = min(minx, x), min(miny, y)
                            maxx, maxy = max(maxx, x), max(maxy, y)
        if maxx < 0:
            return QRect(0, 0, cw, ch)
        x0, y0 = max(0, minx * 4 - 4), max(0, miny * 4 - 4)
        x1, y1 = min(cw, (maxx + 1) * 4 + 4), min(ch, (maxy + 1) * 4 + 4)
        side = min(max(x1 - x0, y1 - y0), cw, ch)
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        x = max(0, min(cx - side // 2, cw - side))
        y = max(0, min(cy - side // 2, ch - side))
        return QRect(x, y, side, side)

    @classmethod
    def load(cls, src: PetSource) -> "PetAtlas | None":
        key = f"{src.kind}:{src.path}:{src.entry}"
        if key in cls._cache:
            return cls._cache[key]
        data = _load_bytes(src)
        if not data:
            return None
        img = QImage.fromData(data)
        if img.isNull():
            return None
        atlas = cls(img)
        if 0 not in atlas.rows:
            return None
        cls._cache[key] = atlas
        return atlas


# --------------------------------------------------------------------------
# Widget
# --------------------------------------------------------------------------

class PetPlayer(QWidget):
    """Plays one pet. ``set_state`` picks the animation row; when idle and the
    cursor is nearby, the pet looks toward it using the look-direction rows."""

    LOOK_RADIUS = 320    # px from the pet's centre where it notices the cursor
    LOOK_DEADZONE = 28

    def __init__(self, size: int = 84, parent=None, *, scale_to_fit: bool = False,
                 min_size: int = 72, max_size: int = 240) -> None:
        super().__init__(parent)
        self._atlas: PetAtlas | None = None
        self._state = "idle"
        self._row = 0
        self._frame = 0
        self._look: int | None = None
        self._dim = False
        self._side = size
        if scale_to_fit:
            # Square slot like Clawd's hero: grows with the card, never below
            # min_size, capped at the hero's 240px.
            self.setMinimumSize(min_size, min_size)
            self.setMaximumSize(max_size, max_size)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        else:
            self.setFixedSize(size, size)
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._advance)
        self._look_timer = QTimer(self)
        self._look_timer.setInterval(120)
        self._look_timer.timeout.connect(self._check_look)
        self._look_timer.start()

    def set_source(self, src: PetSource | None) -> bool:
        atlas = PetAtlas.load(src) if src is not None else None
        self._atlas = atlas
        self._frame = 0
        self._apply_row()
        self.update()
        return atlas is not None

    def has_pet(self) -> bool:
        return self._atlas is not None

    def set_dimmed(self, on: bool) -> None:
        if on != self._dim:
            self._dim = on
            self.update()

    def set_state(self, state: str) -> None:
        if state == self._state:
            return
        self._state = state
        self._frame = 0
        self._apply_row()

    def _apply_row(self) -> None:
        row = STATE_ROW.get(self._state, 0)
        if self._atlas is None or row not in self._atlas.rows:
            row = 0
        self._row = row
        self._timer.stop()
        if self._atlas is not None:
            self._schedule()
        self.update()

    def _schedule(self) -> None:
        durs = self._atlas.durations.get(self._row) or [200]
        ms = durs[self._frame % len(durs)]
        if self._dim and self._row == 0:
            ms *= 3    # a sleepy, slow idle
        self._timer.start(ms)

    def _advance(self) -> None:
        if self._atlas is None:
            return
        n = len(self._atlas.rows.get(self._row) or [None])
        self._frame = (self._frame + 1) % n
        self._schedule()
        self.update()

    def _check_look(self) -> None:
        if self._atlas is None or 9 not in self._atlas.rows or not self.isVisible():
            return
        look = None
        if self._state == "idle":
            c = self.mapToGlobal(QPoint(self.width() // 2, self.height() // 2))
            p = QCursor.pos()
            dx, dy = p.x() - c.x(), p.y() - c.y()
            d = math.hypot(dx, dy)
            if self.LOOK_DEADZONE < d < self.LOOK_RADIUS:
                ang = (math.degrees(math.atan2(dx, -dy)) + 360) % 360
                look = int(round(ang / 22.5)) % 16
        if look != self._look:
            self._look = look
            self.update()

    def paintEvent(self, e) -> None:
        if self._atlas is None:
            return
        if self._look is not None:
            row, col = (9, self._look) if self._look < 8 else (10, self._look - 8)
            frames = self._atlas.rows.get(row) or []
            pm = frames[col] if col < len(frames) else None
        else:
            frames = self._atlas.rows.get(self._row) or self._atlas.rows[0]
            pm = frames[self._frame % len(frames)]
        if pm is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        if self._dim:
            p.setOpacity(0.55)
        side = min(self.width(), self.height())
        target = QRect((self.width() - side) // 2, (self.height() - side) // 2, side, side)
        p.drawPixmap(target, pm, self._atlas.crop)
        p.end()


# --------------------------------------------------------------------------
# Shelf adapter
# --------------------------------------------------------------------------

# Claude activity (transcript.Activity value) -> pet animation row.
ACTIVITY_TO_STATE = {
    "idle": "idle",
    "coding": "running",
    "reading": "review",
    "searching": "running-right",
    "planning": "waving",
    "integrating": "running-left",
    "thinking": "waiting",
}


class PetSprite(PetPlayer):
    """A pet that can stand in for ``SpritePlayer`` on the session shelf, the
    compact list and the subagent row: same constructor shape and the methods
    those widgets call (``set_anims``, ``set_size``, ``stop``, ``resume``)."""

    def __init__(self, source: PetSource | None, size: int = 120, parent=None, *,
                 scale_to_fit: bool = False, min_size: int = 0) -> None:
        super().__init__(size, parent, scale_to_fit=scale_to_fit,
                         min_size=min_size, max_size=260)
        self._size = size
        self._scale = scale_to_fit
        self._key: str | None = None
        self.set_source(source)

    def set_anims(self, key: str, names=None) -> None:
        if key == self._key:
            return
        self._key = key
        activity = key.rsplit(":", 1)[-1]
        self.set_dimmed(activity == "idle")
        self.set_state(ACTIVITY_TO_STATE.get(activity, "idle"))

    def set_size(self, px: int) -> None:
        self._size = px
        if self._scale:
            self.updateGeometry()
        else:
            self.setFixedSize(px, px)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(self._size, self._size)

    def stop(self) -> None:
        self._timer.stop()
        self._look_timer.stop()

    def resume(self) -> None:
        self._look_timer.start()
        self._apply_row()

    def _render_size(self) -> int:
        return min(self.width(), self.height())
