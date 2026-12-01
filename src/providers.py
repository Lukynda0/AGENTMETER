"""Usage readers for other AI coding tools: OpenAI Codex and Google Antigravity.

Both are read locally, with no extra credentials:

* **Codex** writes its rate limits into every session log
  (``~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl``): each ``token_count`` event
  carries ``rate_limits.primary`` (the 5-hour window) and ``.secondary`` (the
  weekly one) with ``used_percent`` and ``resets_at``. The newest log that has
  them is the current state.
* **Antigravity** runs a local language server. It writes its port and CSRF
  token to ``~/.gemini/antigravity/daemon/hub_<port>.json``; its
  ``GetUserStatus`` call returns a ``quotaInfo`` (``remainingFraction``,
  ``resetTime``) for every model. Models share quota pools, so they are grouped
  by vendor (Gemini / Claude / GPT-OSS).

Activity (to animate the pets) comes from file modification times: the newest
Codex rollout and the newest Antigravity conversation database.

The parsing helpers are pure so they can be unit-tested without the tools.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# A tool counts as "working" while its files changed this recently.
WORKING_WINDOW_S = 12.0
# ...and as "asleep" once nothing has changed for this long.
SLEEP_AFTER_S = 30 * 60

_TAIL_BYTES = 512 * 1024


@dataclass
class ProviderWindow:
    label: str                 # e.g. "SESSION (5h)", "GEMINI"
    used_pct: int              # 0..100
    resets_at: float | None    # epoch seconds, None = unknown
    fresh: bool = False        # reset since last seen; a new window starts on use

    def reset_minutes(self, now: float) -> int | None:
        if self.resets_at is None:
            return None
        return max(0, int((self.resets_at - now) // 60))


@dataclass
class ProviderSnapshot:
    provider: str                       # "codex" | "antigravity"
    installed: bool = False             # the tool exists on this machine
    online: bool = False                # we got live/recent usage numbers
    plan: str = ""
    windows: list[ProviderWindow] = field(default_factory=list)
    last_activity: float | None = None  # epoch of newest activity
    active_sessions: int = 0
    note: str = ""                      # short status text when not online
    timestamp: float = field(default_factory=time.time)
    # Filled by provider_panel.ProviderPoller (agent_sessions.py):
    sessions: list = field(default_factory=list)   # TranscriptState per live session
    tokens_5h: int | None = None        # work tokens in the last 5h (None = unknown)
    tokens_7d: int | None = None

    def activity(self, now: float | None = None) -> str:
        """'working' | 'idle' | 'sleep' | 'off'."""
        if not self.installed:
            return "off"
        now = time.time() if now is None else now
        if self.last_activity is None:
            return "sleep"
        age = now - self.last_activity
        if age <= WORKING_WINDOW_S:
            return "working"
        if age >= SLEEP_AFTER_S:
            return "sleep"
        return "idle"

    def max_pct(self) -> int:
        return max((w.used_pct for w in self.windows), default=0)


# --------------------------------------------------------------------------
# Codex
# --------------------------------------------------------------------------

def codex_home() -> Path:
    env = os.environ.get("CODEX_HOME")
    return Path(env) if env else Path.home() / ".codex"


def _window_label(minutes: int | None, fallback: str) -> str:
    if not minutes:
        return fallback
    if minutes == 300:
        return "SESSION (5h)"
    if minutes == 10080:
        return "WEEKLY (7d)"
    if minutes % 1440 == 0:
        return f"{minutes // 1440}-DAY"
    if minutes % 60 == 0:
        return f"{minutes // 60}-HOUR"
    return f"{minutes}-MIN"


def parse_codex_rate_limits(rl: dict, now: float) -> list[ProviderWindow]:
    """``rate_limits`` dict from a Codex ``token_count`` event -> windows.

    A window whose ``resets_at`` is already past has reset since the log was
    written, so it shows 0% rather than the stale figure."""
    out: list[ProviderWindow] = []
    for key, fallback in (("primary", "PRIMARY"), ("secondary", "SECONDARY")):
        w = rl.get(key)
        if not isinstance(w, dict):
            continue
        pct = float(w.get("used_percent") or 0)
        resets_at = w.get("resets_at")
        if resets_at is None and w.get("resets_in_seconds") is not None:
            resets_at = now + float(w["resets_in_seconds"])
        resets_at = float(resets_at) if resets_at is not None else None
        fresh = False
        if resets_at is not None and resets_at <= now:
            pct, resets_at, fresh = 0.0, None, True
        out.append(ProviderWindow(_window_label(w.get("window_minutes"), fallback),
                                  int(round(pct)), resets_at, fresh))
    return out


def _last_rate_limits_in(path: Path) -> dict | None:
    """The newest ``rate_limits`` payload in one rollout file (reads its tail)."""
    try:
        size = path.stat().st_size
        with open(path, "rb") as f:
            if size > _TAIL_BYTES:
                f.seek(size - _TAIL_BYTES)
            chunk = f.read()
    except OSError:
        return None
    for raw in reversed(chunk.split(b"\n")):
        if b'"rate_limits"' not in raw:
            continue
        try:
            ev = json.loads(raw)
        except ValueError:
            continue
        rl = (ev.get("payload") or {}).get("rate_limits")
        if isinstance(rl, dict) and (rl.get("primary") or rl.get("secondary")):
            return rl
    return None


def _recent_rollouts(sessions: Path, limit: int = 40) -> list[Path]:
    """Newest rollout files first, scanning day folders newest-first."""
    files: list[Path] = []
    try:
        years = sorted((p for p in sessions.iterdir() if p.is_dir()), reverse=True)
    except OSError:
        return []
    for y in years:
        for m in sorted((p for p in y.iterdir() if p.is_dir()), reverse=True):
            for d in sorted((p for p in m.iterdir() if p.is_dir()), reverse=True):
                files.extend(d.glob("rollout-*.jsonl"))
                if len(files) >= limit:
                    break
            if len(files) >= limit:
                break
        if len(files) >= limit:
            break

    def mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0
    files.sort(key=mtime, reverse=True)
    return files[:limit]


class CodexReader:
    def __init__(self, home: Path | None = None) -> None:
        self.home = home or codex_home()
        self._cache_key: tuple[str, float] | None = None
        self._cache_rl: dict | None = None

    def read(self, now: float | None = None) -> ProviderSnapshot:
        now = time.time() if now is None else now
        snap = ProviderSnapshot("codex", timestamp=now)
        if not self.home.is_dir():
            snap.note = "Codex not found"
            return snap
        snap.installed = True
        rollouts = _recent_rollouts(self.home / "sessions")
        if rollouts:
            try:
                newest = rollouts[0].stat().st_mtime
            except OSError:
                newest = None
            snap.last_activity = newest
            snap.active_sessions = sum(
                1 for p in rollouts[:12] if _safe_mtime(p) >= now - 120)
        rl = None
        for p in rollouts[:15]:
            key = (str(p), _safe_mtime(p))
            if key == self._cache_key:
                rl = self._cache_rl
            else:
                rl = _last_rate_limits_in(p)
                if rl is not None:
                    self._cache_key, self._cache_rl = key, rl
            if rl is not None:
                break
        if rl is None:
            snap.note = "No usage recorded yet"
            return snap
        snap.windows = parse_codex_rate_limits(rl, now)
        plan = rl.get("plan_type") or ""
        snap.plan = str(plan).capitalize() if plan else ""
        snap.online = bool(snap.windows)
        return snap


def _safe_mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


# --------------------------------------------------------------------------
# Antigravity
# --------------------------------------------------------------------------

def antigravity_home() -> Path:
    return Path.home() / ".gemini" / "antigravity"


def _vendor(label: str) -> str:
    low = label.lower()
    if "claude" in low:
        return "CLAUDE"
    if "gpt" in low:
        return "GPT-OSS"
    return "GEMINI"


def _parse_iso(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def parse_antigravity_status(status: dict, now: float) -> tuple[str, list[ProviderWindow]]:
    """``GetUserStatus`` JSON -> (plan name, one window per vendor group).

    Each vendor's models share a quota pool; the group shows its most-used
    model and the soonest reset. A ``quotaInfo`` without ``remainingFraction``
    means the pool is empty (proto3 drops a zero)."""
    us = status.get("userStatus") or {}
    plan = ((us.get("userTier") or {}).get("name")
            or ((us.get("planStatus") or {}).get("planInfo") or {}).get("planName")
            or "")
    groups: dict[str, ProviderWindow] = {}
    configs = ((us.get("cascadeModelConfigData") or {}).get("clientModelConfigs") or [])
    for m in configs:
        q = m.get("quotaInfo")
        if not isinstance(q, dict):
            continue
        remaining = float(q.get("remainingFraction", 0.0) or 0.0)
        used = int(round((1.0 - max(0.0, min(1.0, remaining))) * 100))
        reset = _parse_iso(q.get("resetTime"))
        fresh = False
        if reset is not None and reset <= now:
            used, reset, fresh = 0, None, True
        name = _vendor(str(m.get("label") or ""))
        g = groups.get(name)
        if g is None:
            groups[name] = ProviderWindow(name, used, reset, fresh)
        else:
            g.used_pct = max(g.used_pct, used)
            if reset is not None and (g.resets_at is None or reset < g.resets_at):
                g.resets_at = reset
    order = {"GEMINI": 0, "CLAUDE": 1, "GPT-OSS": 2}
    return plan, sorted(groups.values(), key=lambda w: order.get(w.label, 9))


_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _ag_user_status(info: dict, timeout: float = 2.5) -> dict | None:
    return _ag_call(info, "GetUserStatus", timeout)


def _ag_quota_summary(info: dict, timeout: float = 2.5) -> dict | None:
    """``RetrieveUserQuotaSummary``: per model group, a 5-hour AND a weekly
    bucket (the numbers Antigravity's own Usage panel shows)."""
    return _ag_call(info, "RetrieveUserQuotaSummary", timeout)


def _ag_call(info: dict, method: str, timeout: float = 2.5) -> dict | None:
    port = info.get("httpPort")
    token = info.get("csrfToken")
    if not port or not token:
        return None
    url = (f"http://127.0.0.1:{int(port)}/"
           f"exa.language_server_pb.LanguageServerService/{method}")
    body = json.dumps({"metadata": {"ideName": "antigravity",
                                    "extensionName": "antigravity",
                                    "locale": "en"}}).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json",
        "Connect-Protocol-Version": "1",
        "X-Codeium-Csrf-Token": str(token),
    })
    try:
        with _NO_PROXY.open(req, timeout=timeout) as r:
            return json.loads(r.read())
    except (OSError, ValueError):
        return None


def _group_short(name: str) -> str:
    low = (name or "").lower()
    if low.startswith("gemini"):
        return "GEMINI"
    if "claude" in low and "gpt" in low:
        return "CLAUDE + GPT"
    if "claude" in low:
        return "CLAUDE"
    if "gpt" in low:
        return "GPT-OSS"
    return (name or "MODELS").upper().replace(" MODELS", "")


def parse_antigravity_quota_summary(summary: dict, now: float) -> list[ProviderWindow]:
    """``RetrieveUserQuotaSummary`` JSON -> windows, per group the 5-hour
    then the weekly bucket ("GEMINI · 5H", "GEMINI · WEEKLY"). A bucket without
    ``remainingFraction`` is empty (proto3 drops a zero)."""
    groups = ((summary or {}).get("response") or summary or {}).get("groups") or []
    out: list[ProviderWindow] = []
    for g in groups:
        short = _group_short(g.get("displayName") or "")
        buckets = g.get("buckets") or []
        order = {"5h": 0, "weekly": 1}
        for b in sorted(buckets, key=lambda b: order.get(b.get("window"), 9)):
            win = b.get("window") or ""
            remaining = float(b.get("remainingFraction", 0.0) or 0.0)
            used = int(round((1.0 - max(0.0, min(1.0, remaining))) * 100))
            reset = _parse_iso(b.get("resetTime"))
            fresh = False
            if reset is not None and reset <= now:
                used, reset, fresh = 0, None, True
            label = f"{short} · " + ("WEEKLY (7d)" if win == "weekly"
                                     else "SESSION (5h)" if win == "5h"
                                     else (b.get("displayName") or win).upper())
            out.append(ProviderWindow(label, used, reset, fresh))
    return out


def _antigravity_installed(home: Path) -> bool:
    if home.is_dir():
        return True
    if sys.platform == "win32":
        la = os.environ.get("LOCALAPPDATA")
        if la and (Path(la) / "Programs" / "antigravity").is_dir():
            return True
    return False


class AntigravityReader:
    def __init__(self, home: Path | None = None) -> None:
        self.home = home or antigravity_home()
        self._good_file: Path | None = None
        self._last_ok: ProviderSnapshot | None = None

    def _activity(self) -> float | None:
        newest = None
        for sub in ("conversations", "annotations"):
            try:
                for p in (self.home / sub).iterdir():
                    t = _safe_mtime(p)
                    if newest is None or t > newest:
                        newest = t
            except OSError:
                pass
        return newest

    def read(self, now: float | None = None, *, fetch_quota: bool = True) -> ProviderSnapshot:
        now = time.time() if now is None else now
        snap = ProviderSnapshot("antigravity", timestamp=now)
        if not _antigravity_installed(self.home):
            snap.note = "Antigravity not found"
            return snap
        snap.installed = True
        snap.last_activity = self._activity()
        if not fetch_quota:
            if self._last_ok is not None:
                snap.online, snap.plan = self._last_ok.online, self._last_ok.plan
                snap.windows = self._last_ok.windows
                snap.note = self._last_ok.note
            return snap
        status = None
        candidates: list[Path] = []
        if self._good_file is not None and self._good_file.exists():
            candidates.append(self._good_file)
        try:
            more = sorted((self.home / "daemon").glob("hub_*.json"),
                          key=_safe_mtime, reverse=True)[:6]
        except OSError:
            more = []
        candidates += [p for p in more if p not in candidates]
        for p in candidates:
            try:
                info = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            status = _ag_user_status(info)
            if status is not None:
                self._good_file = p
                break
        if status is None:
            # Antigravity closed: keep the last numbers but mark them stale.
            if self._last_ok is not None:
                snap.plan, snap.windows = self._last_ok.plan, self._last_ok.windows
                for w in snap.windows:
                    if w.resets_at is not None and w.resets_at <= now:
                        w.used_pct, w.resets_at, w.fresh = 0, None, True
            snap.note = "Antigravity isn't running"
            return snap
        snap.plan, snap.windows = parse_antigravity_status(status, now)
        # Prefer the per-group 5h + weekly buckets when this build offers them.
        try:
            info = json.loads(self._good_file.read_text(encoding="utf-8"))
            summary = _ag_quota_summary(info)
            wins = parse_antigravity_quota_summary(summary, now) if summary else []
        except (OSError, ValueError, AttributeError):
            wins = []
        if wins:
            snap.windows = wins
        snap.online = True
        self._last_ok = snap
        return snap


# --------------------------------------------------------------------------
# Limit alerts (Qt-free; the dashboard delivers them over the user's channels)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class ProviderAlert:
    provider: str      # "codex" | "antigravity"
    window: str        # "Session (5h)", "Gemini", ...
    kind: str          # "approaching" | "reached" | "reset"
    pct: int


class ProviderAlerts:
    """Edge-triggered alerts for the Codex/Antigravity windows, with the same
    rules as the Claude ones (approaching_notify / reset_notify):

    * **approaching** — usage crosses the user's threshold upward (the weekly
      threshold for weekly windows, the session one for the rest);
    * **reached** — usage hits 100% (Codex / Antigravity stop that model, there
      are no paid overage credits to switch to, so it is not called overage);
    * **reset** — a window that was at or above the reset threshold drops back
      by at least ``drop`` points (or rolls over to a fresh window).

    Each window primes silently the first time it is seen, so launching above
    a threshold doesn't nag, and re-arms once usage falls ``margin`` below.
    """

    def __init__(self, margin: int = 5, reset_threshold: int = 75, drop: int = 5) -> None:
        self._margin = margin
        self._reset_threshold = reset_threshold
        self._drop = drop
        self._warned: dict[tuple[str, str], bool] = {}
        self._prev: dict[str, int] = {}

    @staticmethod
    def _pretty(label: str) -> str:
        out = label.replace("SESSION (5h)", "Session (5h)").replace("WEEKLY (7d)", "Weekly (7d)")
        return " ".join(w if any(c.islower() for c in w) or not w.isalpha() else w.title()
                        for w in out.split(" "))

    def observe(self, snap: ProviderSnapshot, *, enabled: bool, session_threshold: int,
                weekly_threshold: int, reached_enabled: bool = True,
                reset_enabled: bool = True) -> list[ProviderAlert]:
        if not snap.windows:
            return []
        events: list[ProviderAlert] = []
        for w in snap.windows:
            axis = f"{snap.provider}:{w.label}"
            pct = int(w.used_pct)
            thr = int(weekly_threshold if "WEEK" in w.label else session_threshold)
            name = self._pretty(w.label)
            prev = self._prev.get(axis)
            self._prev[axis] = pct
            if (axis, "thr") not in self._warned:
                self._warned[(axis, "thr")] = pct >= thr
                self._warned[(axis, "full")] = pct >= 100
                continue
            if reset_enabled and prev is not None and prev >= self._reset_threshold \
                    and (prev - pct >= self._drop or (w.fresh and pct == 0)):
                events.append(ProviderAlert(snap.provider, name, "reset", pct))
            if pct < thr - self._margin:
                self._warned[(axis, "thr")] = False
            if pct < 100 - self._margin:
                self._warned[(axis, "full")] = False
            if not enabled:
                continue
            if thr <= pct < 100 and not self._warned[(axis, "thr")]:
                self._warned[(axis, "thr")] = True
                events.append(ProviderAlert(snap.provider, name, "approaching", pct))
            if reached_enabled and pct >= 100 and not self._warned[(axis, "full")]:
                self._warned[(axis, "full")] = True
                self._warned[(axis, "thr")] = True
                events.append(ProviderAlert(snap.provider, name, "reached", pct))
        return events
