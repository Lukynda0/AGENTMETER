"""Dashboard cards for Codex and Antigravity, on a par with the Claude card.

``ProviderPoller`` reads both tools off the UI thread (providers.py for limits,
agent_sessions.py for live sessions and tokens) and emits snapshots.
``ProviderPanel`` owns one ``ProviderRow`` card per tool and puts them into the
dashboard page next to the Claude card. Each card has, like Claude's:

* a header (tool name · plan · session count),
* a mascot slot — one pet when nothing is running, or a **session shelf** with
  one pet per live session (title, activity, target, sub-agent pets, token
  breakdown on hover) — the very same SessionShelf the Claude card uses,
* full-size limit bars with reset countdowns and token totals.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from PySide6.QtCore import QObject, QThread, Qt, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout,
                               QWidget)

import app_settings
import session_shelf
from agent_sessions import AntigravitySessions, CodexSessions, CodexTokenWindows
from pet_player import PetPlayer, PetSprite, antigravity_pet, codex_pets
from providers import AntigravityReader, CodexReader, ProviderSnapshot
from session_shelf import SessionShelf, UsageBar, apply_overage_bar
from transcript import fmt_tokens
from uiutil import bar_warn_thresholds, format_minutes

FAST_TICK_S = 2          # activity, sessions, Codex limits
QUOTA_EVERY_S = 30       # Antigravity quota call
TOKENS_EVERY_S = 60      # Codex 5h/7d token sums

TITLES = {"codex": "CODEX", "antigravity": "ANTIGRAVITY"}
# Each tool's own colour, used for its card title (fixed across themes, like
# the activity colours): Claude salmon, Codex blue, Antigravity violet — the
# three segments of the app icon.
TOOL_COLORS = {"claude": "#d98f7e", "codex": "#6f8cff", "antigravity": "#a597ff"}
PROVIDERS = ("codex", "antigravity")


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
    if w.fresh:
        return "reset · new window starts on next use"
    if w.used_pct == 0:
        return "not used yet"
    return "reset time not reported"


def _short(label: str) -> str:
    """'SESSION (5h)' -> '5h', 'GEMINI · WEEKLY (7d)' -> 'Gemini week'."""
    s = label.replace(" · ", " ").replace("SESSION (5h)", "5h").replace("WEEKLY (7d)", "week")
    return " ".join(w if w in ("5h", "week") else w.title() for w in s.split())


# --------------------------------------------------------------------------
# Pets for the shelf / compact list
# --------------------------------------------------------------------------

def current_pet_source(provider: str):
    if provider == "antigravity":
        return antigravity_pet()
    pets = codex_pets()
    want = app_settings.get_codex_pet()
    return next((p for p in pets if p.id == want), None) or (pets[0] if pets else None)


def register_pet_factories() -> None:
    """Make the session shelf / compact list draw each tool's pet for its
    sessions (see session_shelf.SPRITE_FACTORIES)."""
    for p in PROVIDERS:
        def factory(_p=p, **kw):
            return PetSprite(current_pet_source(_p), **kw)
        session_shelf.SPRITE_FACTORIES[p] = factory


# --------------------------------------------------------------------------
# Poller
# --------------------------------------------------------------------------

class ProviderPoller(QThread):
    snapshots = Signal(object)    # dict[str, ProviderSnapshot]

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._stop = False
        self._codex = CodexReader()
        self._ag = AntigravityReader()
        self._codex_sessions = CodexSessions()
        self._ag_sessions = AntigravitySessions()
        self._codex_tokens = CodexTokenWindows()
        self._force = False

    def stop(self) -> None:
        self._stop = True

    def refresh_now(self) -> None:
        self._force = True

    def run(self) -> None:
        last_quota = last_tokens = 0.0
        tokens = (None, None)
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
            for key, reader in (("codex", self._codex_sessions),
                                ("antigravity", self._ag_sessions)):
                if out[key].installed:
                    try:
                        out[key].sessions = reader.sessions(now)
                    except Exception:
                        out[key].sessions = []
            if out["codex"].installed and now - last_tokens >= TOKENS_EVERY_S:
                try:
                    tokens = self._codex_tokens.windows(now)
                except Exception:
                    pass
                last_tokens = now
            out["codex"].tokens_5h, out["codex"].tokens_7d = tokens
            # The newest live session counts as activity too (a pet should work
            # while any session is working, not only the newest log).
            for snap in out.values():
                live = [s.last_event_ts for s in snap.sessions if s.last_event_ts]
                if live and (snap.last_activity is None or max(live) > snap.last_activity):
                    snap.last_activity = max(live)
            self.snapshots.emit(out)
            for _ in range(FAST_TICK_S * 10):
                if self._stop or self._force:
                    break
                self.msleep(100)


def pet_state(snap: ProviderSnapshot, prev_activity: str | None, now: float) -> str:
    """Animation for a card's single pet from its tool's snapshot."""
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


# --------------------------------------------------------------------------
# Card
# --------------------------------------------------------------------------

class ProviderRow(QWidget):
    """One tool's card, laid out like the Claude card."""

    def __init__(self, provider: str, parent=None) -> None:
        super().__init__(parent)
        self.provider = provider
        self._snap: ProviderSnapshot | None = None
        self._prev_activity: str | None = None
        self._celebrate_until = 0.0

        # Two parts, like the Claude card, so the side-by-side layout can put
        # the agents (header + pets) in a column and the limits further down.
        self._card_layout = QVBoxLayout(self)
        self._card_layout.setContentsMargins(0, 0, 0, 0)
        self._card_layout.setSpacing(12)
        self.agents_w = QWidget()
        col = QVBoxLayout(self.agents_w)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(12)
        self.limits_w = QWidget()
        lcol = QVBoxLayout(self.limits_w)
        lcol.setContentsMargins(0, 0, 0, 0)
        lcol.setSpacing(12)
        self._card_layout.addWidget(self.agents_w, 1)
        self._card_layout.addWidget(self.limits_w, 0)
        self.limits_title = QLabel(TITLES.get(provider, provider.upper()), objectName="provName")
        self.limits_title.setStyleSheet(f"color: {TOOL_COLORS.get(provider, '')};")
        self.limits_title.hide()
        lcol.addWidget(self.limits_title)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.name = QLabel(TITLES.get(provider, provider.upper()), objectName="provName")
        self.name.setStyleSheet(f"color: {TOOL_COLORS.get(provider, '')};")
        self.state = QLabel("", objectName="provState")
        head.addWidget(self.name)
        head.addStretch(1)
        head.addWidget(self.state)
        col.addLayout(head)

        # Mascot slot: the single pet when no session is live, else a shelf
        # with one pet per session — the same arrangement as the Claude card.
        self.pet = PetPlayer(scale_to_fit=True)
        self.pet.setMaximumWidth(16777215)
        col.addWidget(self.pet, 1)
        self.shelf = SessionShelf()
        self.shelf.hide()
        self.shelf.setMinimumHeight(SessionShelf.MIN_MASCOT + 130)
        col.addWidget(self.shelf, 1)

        self._bars_box = QGridLayout()
        self._bars_box.setHorizontalSpacing(24)
        self._bars_box.setVerticalSpacing(12)
        self._side = False
        lcol.addLayout(self._bars_box)
        self.note = QLabel("", objectName="reset")
        self.note.setWordWrap(True)
        self.note.hide()
        lcol.addWidget(self.note)
        self._bars: list[tuple[QLabel, QLabel, UsageBar, QLabel, QWidget]] = []
        self.reload_pet()

    def restore_parts(self) -> None:
        """Back to one card: agents over limits inside this widget."""
        self._card_layout.insertWidget(0, self.agents_w, 1)
        self._card_layout.addWidget(self.limits_w, 0)
        self.limits_title.hide()

    # -- pet ---------------------------------------------------------------
    def reload_pet(self) -> None:
        self.pet.set_source(current_pet_source(self.provider))
        # Shelf tiles keep the pet they were made with; drop them so the next
        # update rebuilds them with the newly chosen pet.
        self.shelf.set_sessions([])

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
            self._bars.append((label, pct, bar, reset, w))
            self._place_bars()
        for i, (*_, w) in enumerate(self._bars):
            w.setVisible(i < n)

    def _place_bars(self) -> None:
        for i, (*_, w) in enumerate(self._bars):
            self._bars_box.removeWidget(w)
        for i, (*_, w) in enumerate(self._bars):
            r, c = (i // 2, i % 2) if self._side else (i, 0)
            self._bars_box.addWidget(w, r, c)
        for c in range(2):
            self._bars_box.setColumnStretch(c, 1 if (self._side or c == 0) else 0)

    def set_side_by_side(self, on: bool) -> None:
        if on != self._side:
            self._side = on
            self._place_bars()

    def visible_sessions(self) -> list:
        snap = self._snap
        if snap is None:
            return []
        states = list(snap.sessions)
        if not app_settings.get_show_multiple_sessions():
            states = states[:1]
        if not app_settings.get_show_subagents():
            from dataclasses import replace
            states = [replace(s, agents=[]) for s in states]
            for s, orig in zip(states, snap.sessions):
                s.provider = getattr(orig, "provider", None)
        return states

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

        sessions = self.visible_sessions()
        if sessions:
            self.pet.hide()
            self.shelf.show()
            # The card header already says how many are active.
            self.shelf.set_header_visible(False)
            self.shelf.set_show_tokens(app_settings.get_show_token_usage())
            self.shelf.set_sessions(sessions)
        else:
            self.shelf.hide()
            self.shelf.set_sessions([])
            self.pet.show()

        bits = []
        if snap.plan:
            bits.append(snap.plan)
        live = sum(1 for s in snap.sessions if not s.is_stale)
        if len(snap.sessions) > 1:
            bits.append(f"{len(snap.sessions)} sessions · {live} active")
        elif live:
            bits.append("working…")
        else:
            bits.append({"working": "working…", "idle": "idle", "sleep": "asleep",
                         "off": "not installed"}[act])
        self.state.setText(" · ".join(bits))

        self._ensure_bars(len(snap.windows))
        self.render_resets(now)
        stale = not snap.online and bool(snap.windows)
        self.note.setText(snap.note + (" (showing last known)" if stale else ""))
        self.note.setVisible(bool(snap.note))

    def _tokens_for(self, label: str) -> int | None:
        s = self._snap
        if s is None or not app_settings.get_show_token_usage():
            return None
        if label.startswith("SESSION"):
            return s.tokens_5h
        if label.startswith("WEEKLY"):
            return s.tokens_7d
        return None

    def render_resets(self, now: float | None = None) -> None:
        snap = self._snap
        if snap is None:
            return
        now = time.time() if now is None else now
        s_warn, w_warn = bar_warn_thresholds()
        for (label, pct, bar, reset, _), w in zip(self._bars, snap.windows):
            warn = w_warn if "WEEK" in w.label else s_warn
            apply_overage_bar(label, pct, bar, w.label, w.used_pct, warn)
            text = _reset_text(w, now)
            tok = self._tokens_for(w.label)
            if tok is not None:
                text += f" · {fmt_tokens(tok)}"
            reset.setText(text)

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
        line = f"{TITLES[s.provider].title()}: " + " · ".join(parts)
        if app_settings.get_show_token_usage() and s.tokens_5h is not None:
            line += f" · {fmt_tokens(s.tokens_5h)} (5h)"
        return line


class ProviderPanel(QObject):
    """Owns the Codex and Antigravity cards. ``attach`` puts them (each after a
    divider) straight into the dashboard page's layout with stretch 1, the
    same share of the page as the Claude card."""

    changed = Signal()

    def __init__(self, dashboard) -> None:
        super().__init__(dashboard)
        register_pet_factories()
        self.rows = {p: ProviderRow(p) for p in PROVIDERS}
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

    def set_side_by_side(self, on: bool) -> None:
        for row in self.rows.values():
            row.set_side_by_side(on)

    def set_columns(self, on: bool) -> None:
        self._columns = on
        for row in self.rows.values():
            row.limits_title.setVisible(on)
        self._refresh_visibility()

    def snapshot(self, p: str) -> ProviderSnapshot | None:
        return self._snaps.get(p)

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
            columns = getattr(self, "_columns", False)
            row.setVisible(on and not columns)
            row.agents_w.setVisible(on)
            row.limits_w.setVisible(on)
            if p in self._dividers:
                self._dividers[p].setVisible(on and above and not columns)
            above = above or on

    def settings_changed(self) -> None:
        self._refresh_visibility()
        for p, snap in self._snaps.items():
            if self._is_on(p):
                self.rows[p].apply(snap)

    def reload_pets(self) -> None:
        for row in self.rows.values():
            row.reload_pet()
        for p, snap in self._snaps.items():
            if self._is_on(p):
                self.rows[p].apply(snap)

    def _on_tick(self) -> None:
        for p, row in self.rows.items():
            if self._is_on(p):
                row.render_resets()

    def compact_sessions(self) -> list:
        """Live Codex/Antigravity sessions for the compact list (pets included
        via each state's ``provider``)."""
        out = []
        for p, row in self.rows.items():
            if self._is_on(p):
                out.extend(row.visible_sessions())
        return out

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


# --------------------------------------------------------------------------
# --mock: synthetic Codex / Antigravity data (no files read)
# --------------------------------------------------------------------------

class MockProviderFeed(QObject):
    """Drives the cards with made-up sessions and limits for ``--mock``,
    cycling activities the way the Claude mock does, so every state can be
    seen (and screenshotted) without running the tools."""

    snapshots = Signal(object)

    _CODEX = [("Refactor billing service", "C:/code/billing"),
              ("Fix flaky e2e tests", "C:/code/webapp")]
    _AG = [("Redesign landing page", "C:/code/site")]
    _CYCLE = ["coding", "reading", "thinking", "searching", "planning", "integrating"]
    _TARGETS = {"coding": "invoice.py", "reading": "rg TODO src", "thinking": None,
                "searching": "pricing tiers 2026", "planning": "spawn_agent",
                "integrating": "github/list_issues"}

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._phase = 0
        self._t0 = time.time()
        self._timer = QTimer(self)
        self._timer.setInterval(4000)
        self._timer.timeout.connect(self._emit)

    def start(self) -> None:
        self._emit()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def wait(self, *_a) -> bool:
        return True

    def _state(self, provider, idx, title, cwd, act_name, agents=0, tokens=0, stale=False):
        from transcript import Activity, AgentState, TokenUsage, TranscriptState
        act = Activity(act_name)
        tk = TokenUsage()
        tk.input, tk.output, tk.cache_read = tokens, tokens // 9, tokens * 6
        st = TranscriptState(
            activity=Activity.IDLE if stale else act,
            tool_name=act_name, transcript_path=None,
            last_event_ts=time.time() - (240 if stale else 2),
            session_id=f"mock-{provider}-{idx}", cwd=cwd, project_name=title,
            target=self._TARGETS.get(act_name), is_stale=stale,
            agents=[AgentState(f"mock-{provider}-{idx}-a{i}",
                               Activity(self._CYCLE[(i + self._phase) % len(self._CYCLE)]),
                               "agent") for i in range(agents)],
            tokens=tk)
        st.provider = provider
        return st

    def _emit(self) -> None:
        from providers import ProviderWindow
        now = time.time()
        ph = self._phase
        self._phase += 1
        cyc = self._CYCLE
        codex = ProviderSnapshot("codex", installed=True, online=True, plan="Plus",
                                 last_activity=now - 1, timestamp=now)
        codex.windows = [ProviderWindow("SESSION (5h)", 41 + ph % 5, now + 2 * 3600 + 1200),
                         ProviderWindow("WEEKLY (7d)", 63, now + 3 * 86400 + 5 * 3600)]
        codex.sessions = [
            self._state("codex", 0, *self._CODEX[0], cyc[ph % 6], agents=2, tokens=412_000),
            self._state("codex", 1, *self._CODEX[1], cyc[(ph + 2) % 6], tokens=96_000,
                        stale=ph % 3 == 2),
        ]
        codex.tokens_5h, codex.tokens_7d = 1_240_000, 8_900_000
        ag = ProviderSnapshot("antigravity", installed=True, online=True,
                              plan="Google AI Pro", last_activity=now - 1, timestamp=now)
        ag.windows = [ProviderWindow("GEMINI · SESSION (5h)", 22 + ph % 4, now + 4 * 3600),
                      ProviderWindow("GEMINI · WEEKLY (7d)", 6, now + 6 * 86400 + 16 * 3600),
                      ProviderWindow("CLAUDE + GPT · SESSION (5h)", 8, now + 4 * 3600 + 3000),
                      ProviderWindow("CLAUDE + GPT · WEEKLY (7d)", 3, now + 5 * 86400)]
        ag.sessions = [self._state("antigravity", 0, *self._AG[0], cyc[(ph + 4) % 6],
                                   agents=1)]
        self.snapshots.emit({"codex": codex, "antigravity": ag})

    def mock_stats(self) -> dict:
        """Synthetic month stats for the Stats page in --mock."""
        import random
        from collections import Counter
        from datetime import date, timedelta
        from transcript import Activity
        rnd = random.Random(7)

        def heat():
            g = [[0] * 24 for _ in range(7)]
            for d in range(7):
                for h in range(24):
                    base = 6 if 9 <= h <= 18 and d < 5 else (2 if 19 <= h <= 23 else 0)
                    g[d][h] = max(0, int(rnd.gauss(base, 2)))
            return g
        today = date.today()
        return {
            "codex": {"sessions": 38, "tokens": 21_400_000, "steps": 0,
                      "models": Counter({"gpt-6.2-sol": 12_900_000, "gpt-6-luna": 6_100_000,
                                         "codex-auto-review": 2_400_000}),
                      "activity": Counter({Activity.CODING: 410, Activity.READING: 260,
                                           Activity.THINKING: 180, Activity.PLANNING: 40,
                                           Activity.INTEGRATING: 35, Activity.SEARCHING: 22}),
                      "heat": heat(), "days": set(), "streak": (6, 11),
                      "busiest_day": (today - timedelta(days=3), 2_300_000)},
            "antigravity": {"sessions": 24, "tokens": 0, "steps": 4_812,
                            "models": Counter(),
                            "activity": Counter({Activity.THINKING: 900, Activity.CODING: 720,
                                                 Activity.READING: 310, Activity.PLANNING: 140,
                                                 Activity.SEARCHING: 60}),
                            "heat": heat(), "days": set(), "streak": (3, 9),
                            "busiest_day": (today - timedelta(days=1), 611)},
        }
