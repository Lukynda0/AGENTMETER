"""Dashboard rows for Codex and Antigravity: a pet beside that tool's limits.

``ProviderPoller`` reads both tools off the UI thread (see providers.py) and
emits snapshots; ``ProviderPanel`` renders one ``ProviderRow`` per tool that
is installed and switched on in Settings. Each row's pet animates from the
tool's activity and how close it is to its limit.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from PySide6.QtCore import QObject, QThread, Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

import app_settings
from pet_player import PetPlayer, antigravity_pet, codex_pets
from providers import AntigravityReader, CodexReader, ProviderSnapshot
from session_shelf import UsageBar, apply_overage_bar
from uiutil import bar_warn_thresholds, format_minutes

FAST_TICK_S = 3          # activity + Codex log check
QUOTA_EVERY_S = 30       # Antigravity quota call

TITLES = {"codex": "CODEX", "antigravity": "ANTIGRAVITY"}


@dataclass
class ProviderScopedWindow:
    """A Codex/Antigravity limit shaped like a scoped window, so the compact
    and mini views can show it with their existing extra-limit rows."""
    key: str
    label: str        # "CODEX · SESSION (5h)" (compact view title)
    name: str         # "Codex 5h" (mini view caption)
    pct: int
    resets_at: float | None
    fresh: bool = False


def _reset_text(w, now: float) -> str:
    mins = w.reset_minutes(now)
    if mins is not None:
        return f"resets in {format_minutes(mins)}"
    return "reset · new window starts on next use" if w.fresh else "reset time not reported"


def _short(label: str) -> str:
    return {"SESSION (5h)": "5h", "WEEKLY (7d)": "week"}.get(label, label.title())


class ProviderPoller(QThread):
    snapshots = Signal(object)    # dict[str, ProviderSnapshot]

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._stop = False
        self._codex = CodexReader()
        self._ag = AntigravityReader()
        self._force = False

    def stop(self) -> None:
        self._stop = True

    def refresh_now(self) -> None:
        self._force = True

    def run(self) -> None:
        last_quota = 0.0
        while not self._stop:
            now = time.time()
            fetch = self._force or now - last_quota >= QUOTA_EVERY_S
            self._force = False
            out: dict[str, ProviderSnapshot] = {}
            try:
                out["codex"] = self._codex.read(now)
            except Exception as exc:   # never let a parse bug kill the thread
                out["codex"] = ProviderSnapshot("codex", installed=True,
                                                note=f"read error: {exc}")
            try:
                out["antigravity"] = self._ag.read(now, fetch_quota=fetch)
                if fetch:
                    last_quota = now
            except Exception as exc:
                out["antigravity"] = ProviderSnapshot("antigravity", installed=True,
                                                      note=f"read error: {exc}")
            self.snapshots.emit(out)
            for _ in range(FAST_TICK_S * 10):
                if self._stop or self._force:
                    break
                self.msleep(100)


def pet_state(snap: ProviderSnapshot, prev_activity: str | None, now: float) -> str:
    """Animation for a pet from its tool's snapshot."""
    act = snap.activity(now)
    if snap.windows and snap.max_pct() >= 100:
        return "failed"
    if act == "working":
        return "running"
    if prev_activity == "working":
        return "jumping"           # just finished a turn
    if snap.windows and snap.max_pct() >= 90:
        return "waiting"
    return "idle"


class ProviderRow(QWidget):
    """One tool's card, laid out like the Claude card: a header, the pet in a
    stretchy slot, then full-size bars (same fonts and bar height)."""

    def __init__(self, provider: str, parent=None) -> None:
        super().__init__(parent)
        self.provider = provider
        self._snap: ProviderSnapshot | None = None
        self._prev_activity: str | None = None
        self._celebrate_until = 0.0

        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.name = QLabel(TITLES.get(provider, provider.upper()), objectName="provName")
        self.state = QLabel("", objectName="provState")
        head.addWidget(self.name)
        head.addStretch(1)
        head.addWidget(self.state)
        col.addLayout(head)

        # The pet fills its slot (it centres itself when painting), like the
        # Claude card's hero mascot.
        self.pet = PetPlayer(scale_to_fit=True)
        self.pet.setMaximumWidth(16777215)
        col.addWidget(self.pet, 1)

        self._bars_box = QVBoxLayout()
        self._bars_box.setSpacing(12)
        col.addLayout(self._bars_box)
        self.note = QLabel("", objectName="reset")
        self.note.setWordWrap(True)
        self.note.hide()
        col.addWidget(self.note)
        self._bars: list[tuple[QLabel, QLabel, UsageBar, QLabel, QWidget]] = []
        self.reload_pet()

    # -- pet ---------------------------------------------------------------
    def reload_pet(self) -> None:
        if self.provider == "antigravity":
            src = antigravity_pet()
        else:
            pets = codex_pets()
            want = app_settings.get_codex_pet()
            src = next((p for p in pets if p.id == want), None) or (pets[0] if pets else None)
        self.pet.set_source(src)

    # -- bars --------------------------------------------------------------
    def _ensure_bars(self, n: int) -> None:
        while len(self._bars) < n:
            w = QWidget()
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(4)
            h = QHBoxLayout()
            label = QLabel("", objectName="rowLabel")
            pct = QLabel("-", objectName="pct")
            pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            h.addWidget(label)
            h.addStretch(1)
            h.addWidget(pct)
            v.addLayout(h)
            bar = UsageBar(height=14)
            v.addWidget(bar)
            reset = QLabel("", objectName="reset")
            v.addWidget(reset)
            self._bars_box.addWidget(w)
            self._bars.append((label, pct, bar, reset, w))
        for i, (*_, w) in enumerate(self._bars):
            w.setVisible(i < n)

    def apply(self, snap: ProviderSnapshot) -> None:
        now = time.time()
        act = snap.activity(now)
        state = pet_state(snap, self._prev_activity, now)
        if state == "jumping":
            self._celebrate_until = now + 2.5
        elif now < self._celebrate_until and state == "idle":
            state = "jumping"
        self._prev_activity = act
        self._snap = snap
        self.pet.set_state(state)
        self.pet.set_dimmed(act in ("sleep", "off") or (not snap.online and not snap.windows))

        bits = []
        if snap.plan:
            bits.append(snap.plan)
        bits.append({"working": "working…", "idle": "idle", "sleep": "asleep",
                     "off": "not installed"}[act])
        if snap.provider == "codex" and snap.active_sessions > 1:
            bits.append(f"{snap.active_sessions} sessions")
        self.state.setText(" · ".join(bits))

        self._ensure_bars(len(snap.windows))
        self.render_resets(now)
        stale = not snap.online and bool(snap.windows)
        self.note.setText(snap.note + (" (showing last known)" if stale else ""))
        self.note.setVisible(bool(snap.note))

    def render_resets(self, now: float | None = None) -> None:
        snap = self._snap
        if snap is None:
            return
        now = time.time() if now is None else now
        s_warn, w_warn = bar_warn_thresholds()
        for (label, pct, bar, reset, _), w in zip(self._bars, snap.windows):
            warn = w_warn if "WEEK" in w.label else s_warn
            apply_overage_bar(label, pct, bar, w.label, w.used_pct, warn)
            mins = w.reset_minutes(now)
            reset.setText(_reset_text(w, now))

    def tooltip_line(self) -> str:
        s = self._snap
        if s is None or not s.windows:
            return ""
        now = time.time()
        parts = []
        for w in s.windows:
            m = w.reset_minutes(now)
            parts.append(f"{_short(w.label)} {w.used_pct}%"
                         + (f" ({format_minutes(m)})" if m is not None else ""))
        return f"{TITLES[s.provider].title()}: " + " · ".join(parts)


class ProviderPanel(QObject):
    """Owns the Codex and Antigravity cards. ``attach`` puts them (each after a
    divider) straight into the dashboard page's layout with stretch 1, the
    same share of the page as the Claude card."""

    def __init__(self, dashboard) -> None:
        super().__init__(dashboard)
        self.rows = {p: ProviderRow(p) for p in ("codex", "antigravity")}
        self._dividers: dict[str, QFrame] = {}
        self._snaps: dict[str, ProviderSnapshot] = {}
        self._on: dict[str, bool] = {p: False for p in self.rows}
        self._tick = QTimer(self)
        self._tick.setInterval(1000)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()

    def attach(self, page_layout) -> None:
        for p, row in self.rows.items():
            div = QFrame(objectName="provDivider")
            div.setFixedHeight(1)
            div.hide()
            row.hide()
            self._dividers[p] = div
            page_layout.addWidget(div)
            page_layout.addWidget(row, 1)

    def _is_on(self, p: str) -> bool:
        return self._on.get(p, False)

    def apply(self, snaps: dict) -> None:
        self._snaps = dict(snaps)
        self._refresh_visibility()
        for p, snap in snaps.items():
            if self._is_on(p):
                self.rows[p].apply(snap)

    def _refresh_visibility(self) -> None:
        shown = {"codex": app_settings.get_show_codex(),
                 "antigravity": app_settings.get_show_antigravity()}
        above = app_settings.get_show_claude()   # a card above this one?
        for p, row in self.rows.items():
            snap = self._snaps.get(p)
            on = bool(shown.get(p)) and snap is not None and snap.installed
            self._on[p] = on
            row.setVisible(on)
            if p in self._dividers:
                self._dividers[p].setVisible(on and above)
            above = above or on

    def settings_changed(self) -> None:
        self._refresh_visibility()
        for p, snap in self._snaps.items():
            if self._is_on(p):
                self.rows[p].apply(snap)

    def reload_pets(self) -> None:
        for row in self.rows.values():
            row.reload_pet()

    def _on_tick(self) -> None:
        for p, row in self.rows.items():
            if self._is_on(p):
                row.render_resets()

    def scoped_items(self, now: float | None = None) -> list:
        """``(window, reset_minutes, warn_at)`` rows for the compact/mini views."""
        now = time.time() if now is None else now
        s_warn, w_warn = bar_warn_thresholds()
        out = []
        for p, row in self.rows.items():
            snap = self._snaps.get(p)
            if snap is None or not self._is_on(p):
                continue
            title = TITLES[p]
            for w in snap.windows:
                mins = w.reset_minutes(now)
                out.append((ProviderScopedWindow(
                    f"provider:{p}:{w.label}", f"{title} · {w.label}",
                    f"{title.title()} {_short(w.label)}", w.used_pct, w.resets_at,
                    w.fresh),
                    mins or 0, w_warn if "WEEK" in w.label else s_warn))
        return out

    def tooltip_lines(self) -> list[str]:
        out = []
        for p, row in self.rows.items():
            if self._is_on(p):
                line = row.tooltip_line()
                if line:
                    out.append(line)
        return out
