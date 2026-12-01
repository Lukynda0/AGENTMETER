"""Live sessions, token windows and monthly stats for Codex and Antigravity.

The Claude side reads Claude Code transcripts (transcript.py). This module
gives Codex and Antigravity the same features, reading each tool's own local
files, and returns the SAME ``TranscriptState`` / ``AgentState`` /
``TokenUsage`` objects, so the session shelf, compact list, tooltips and
token lines render them exactly like Claude sessions.

* **Codex** — every thread is a rollout log
  (``~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl``): its first line
  (``session_meta``) has the thread id, cwd and ``parent_thread_id`` (set for
  sub-agents and auto-reviews), and the last tool call / reasoning / message
  says what it is doing. Titles come from ``~/.codex/session_index.jsonl``.
  Token counts come from ``token_count`` events (``last_token_usage`` per
  turn, ``total_token_usage`` per thread).
* **Antigravity** — ``~/.gemini/antigravity/conversation_summaries.db`` lists
  conversations (title, workspace, parent conversation for sub-agents, last
  change); each conversation's own ``conversations/<id>.db`` has its steps,
  and tool-call steps carry the tool name and JSON arguments. Antigravity does
  not store token counts locally, so it shows none.

Everything here is Qt-free except the shared dataclasses it imports.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlparse

from providers import antigravity_home, codex_home
from transcript import (
    ACTIVE_WINDOW_SECONDS,
    AGENT_STALE_SECONDS,
    MAX_AGENTS_PER_SESSION,
    MAX_SESSIONS,
    STALE_SECONDS,
    Activity,
    AgentState,
    TokenUsage,
    TranscriptState,
)

# A sub-agent stays as a child mascot while it changed this recently. Codex and
# Antigravity agents write less often than Claude Code's, so a bit longer than
# Claude's AGENT_ACTIVE_SECONDS.
AGENT_ACTIVE_SECONDS = 90
_TAIL = 384 * 1024

# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

_READ_CMD = re.compile(
    r"^\s*(?:&\s*)?(?:Get-Content|gc|cat|type|more|less|head|tail|rg|grep|findstr|"
    r"Select-String|sls|ls|dir|Get-ChildItem|gci|tree|find|Get-Item|Test-Path|wc|"
    r"Resolve-Path|Get-Location|pwd|stat|file|sed\s+-n|awk|jq|"
    r"git\s+(?:status|log|diff|show|branch|blame|grep|ls-files))\b",
    re.I)
_SEARCH_WORDS = re.compile(r"\b(?:search_query|web_search|websearch|image_query|"
                           r"open_page|web\.run|fetch_url|browse|curl|wget|"
                           r"Invoke-WebRequest|iwr|Invoke-RestMethod)\b", re.I)


def _short(s: str | None, n: int = 60) -> str | None:
    if not s:
        return None
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _base(path: str | None) -> str | None:
    if not path:
        return None
    return re.split(r"[\\/]", str(path).rstrip("\\/"))[-1] or str(path)


def classify_command(cmd: str | list | None) -> tuple[Activity, str | None]:
    """A shell command -> READING for look-only commands, SEARCHING for web
    fetches, CODING for everything else; target = the command itself."""
    if isinstance(cmd, list):
        cmd = " ".join(str(c) for c in cmd)
    cmd = (cmd or "").strip()
    # `powershell -Command "..."` / `bash -lc "..."` wrappers: look inside.
    m = re.match(r"^(?:pwsh|powershell(?:\.exe)?|bash|sh|cmd(?:\.exe)?)\s+(?:-\w+\s+)*"
                 r"[\"']?(.*)$", cmd, re.I | re.S)
    inner = m.group(1) if m else cmd
    if _SEARCH_WORDS.search(inner):
        return Activity.SEARCHING, _short(inner)
    if _READ_CMD.match(inner):
        return Activity.READING, _short(inner)
    return Activity.CODING, _short(inner)


_PATCH_FILE = re.compile(r"\*\*\* (?:Update|Add|Delete) File: ([^\n\r]+)")
_JS_CMD = re.compile(r"""\bcmd\s*:\s*(["'`])(.*?)(?<!\\)\1""", re.S)
_JS_MCP = re.compile(r"\bmcp__([A-Za-z0-9_\-]+?)__([A-Za-z0-9_\-]+)")


def classify_codex_code(text: str) -> tuple[Activity, str | None, str | None]:
    """Codex "code mode": one ``exec`` call runs JavaScript that calls tools.
    Pick the most telling tool it uses. Returns (activity, tool, target)."""
    t = text or ""
    m = _PATCH_FILE.search(t)
    if "apply_patch" in t or m:
        return Activity.CODING, "apply_patch", _base(m.group(1).strip()) if m else None
    m = _JS_MCP.search(t)
    if m:
        return Activity.INTEGRATING, "mcp", f"{m.group(1)}/{m.group(2)}"
    if re.search(r"\b(?:spawn_agent|send_message|wait_agent|followup_task|update_plan)\b", t):
        return Activity.PLANNING, "agents", None
    if _SEARCH_WORDS.search(t) and "exec_command" not in t:
        return Activity.SEARCHING, "web", None
    m = _JS_CMD.search(t)
    if m:
        act, target = classify_command(m.group(2).encode().decode("unicode_escape", "ignore")
                                       if "\\" in m.group(2) else m.group(2))
        return act, "exec_command", target
    if "ALL_TOOLS" in t or "tools." not in t:
        return Activity.THINKING, None, None
    return Activity.CODING, "exec", None


def classify_codex_item(p: dict) -> tuple[Activity, str | None, str | None] | None:
    """One rollout ``response_item`` payload -> (activity, tool, target), or
    None for items that say nothing about what the agent is doing."""
    typ = p.get("type")
    if typ == "reasoning":
        return Activity.THINKING, None, None
    if typ == "message":
        return (Activity.THINKING, None, None) if p.get("role") == "assistant" else None
    if typ == "web_search_call":
        q = (p.get("action") or {}).get("query")
        return Activity.SEARCHING, "web_search", _short(q)
    if typ == "custom_tool_call":
        name = p.get("name") or ""
        text = p.get("input") or ""
        if name == "apply_patch":
            m = _PATCH_FILE.search(text)
            return Activity.CODING, "apply_patch", _base(m.group(1).strip()) if m else None
        return classify_codex_code(text)
    if typ == "function_call":
        name = p.get("name") or ""
        ns = p.get("namespace") or ""
        try:
            args = json.loads(p.get("arguments") or "{}")
        except ValueError:
            args = {}
        if not isinstance(args, dict):
            args = {}
        if ns.startswith("mcp__"):
            server = ns[5:].strip("_") or "mcp"
            return Activity.INTEGRATING, name, f"{server}/{name}"
        if ns == "collaboration" or name in ("update_plan", "spawn_agent"):
            return Activity.PLANNING, name, _short(args.get("task_name") or args.get("target")
                                                     or name)
        if name in ("shell", "exec_command", "shell_command", "local_shell", "container.exec"):
            act, target = classify_command(args.get("cmd") or args.get("command"))
            return act, name, target
        if name == "apply_patch":
            m = _PATCH_FILE.search(args.get("input") or "")
            return Activity.CODING, name, _base(m.group(1).strip()) if m else None
        if "search" in name or "web" in name or "fetch" in name:
            return Activity.SEARCHING, name, _short(args.get("query") or args.get("url"))
        if name in ("view_image", "read_file", "list_dir"):
            return Activity.READING, name, _base(args.get("path"))
        return Activity.CODING, name, None
    return None


_AG_READ = {"view_file", "read_file", "list_dir", "find_by_name", "grep_search",
            "view_code_item", "view_file_outline", "codebase_search", "read_resource",
            "list_resources", "read_terminal"}
_AG_WRITE = {"write_file", "write_to_file", "replace_file_content", "edit_file",
             "multi_replace_file_content", "delete_file"}
_AG_PLAN = {"invoke_subagent", "manage_subagents", "define_subagent", "manage_task",
            "update_steps", "schedule", "send_message", "exit_plan_mode", "update_focus",
            "task_boundary", "notify_user"}
_AG_WEB = {"search_web", "webview_browser", "read_url_content", "browser_subagent",
           "read_browser_page", "open_browser_url"}


def classify_antigravity_tool(name: str, args: dict) -> tuple[Activity, str | None]:
    """An Antigravity tool call -> (activity, target)."""
    n = (name or "").lower()
    path = (args.get("AbsolutePath") or args.get("Path") or args.get("TargetFile")
            or args.get("DirectoryPath") or args.get("SearchPath") or args.get("File"))
    if n == "run_command":
        return classify_command(args.get("CommandLine") or args.get("Command"))
    if n in _AG_READ:
        return Activity.READING, _short(args.get("Query") or args.get("Pattern")) \
            if n in ("grep_search", "codebase_search") else _base(path)
    if n in _AG_WRITE:
        return Activity.CODING, _base(path)
    if n in _AG_PLAN:
        return Activity.PLANNING, _short(args.get("focus") or args.get("Name")
                                         or args.get("name") or n)
    if n in _AG_WEB:
        return Activity.SEARCHING, _short(args.get("query") or args.get("Query")
                                          or args.get("Url") or args.get("url"))
    if n.startswith("mcp"):
        return Activity.INTEGRATING, n
    if n == "ask_question":
        return Activity.THINKING, None
    return Activity.CODING, n or None


# ---------------------------------------------------------------------------
# Codex
# ---------------------------------------------------------------------------

def _iso(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _read_first_line(p: Path, limit: int = 4 * 1024 * 1024) -> dict:
    try:
        with open(p, "rb") as f:
            line = f.readline(limit)
        return json.loads(line)
    except (OSError, ValueError):
        return {}


def _read_tail(p: Path, size: int = _TAIL) -> list[bytes]:
    try:
        n = p.stat().st_size
        with open(p, "rb") as f:
            if n > size:
                f.seek(n - size)
                f.readline()            # drop the partial first line
            return f.read().split(b"\n")
    except OSError:
        return []


def _codex_tokens(total: dict | None) -> TokenUsage:
    t = TokenUsage()
    if not isinstance(total, dict):
        return t
    cached = int(total.get("cached_input_tokens") or 0)
    t.input = max(0, int(total.get("input_tokens") or 0) - cached)
    t.output = int(total.get("output_tokens") or 0)
    t.cache_read = cached
    t.cache_write = int(total.get("cache_write_input_tokens") or 0)
    return t


def _codex_turn_work(last: dict | None) -> int:
    if not isinstance(last, dict):
        return 0
    cached = int(last.get("cached_input_tokens") or 0)
    return max(0, int(last.get("input_tokens") or 0) - cached) + int(last.get("output_tokens") or 0)


class _CodexThread:
    """What one rollout's tail says right now."""
    __slots__ = ("path", "id", "parent", "cwd", "activity", "tool", "target",
                 "last_ts", "finished", "tokens", "model")

    def __init__(self, path: Path) -> None:
        self.path = path
        meta = (_read_first_line(path).get("payload") or {})
        self.id = meta.get("id") or path.stem
        self.parent = meta.get("parent_thread_id")
        self.cwd = meta.get("cwd")
        self.activity, self.tool, self.target = Activity.IDLE, None, None
        self.last_ts: float | None = None
        self.finished = False
        self.tokens = TokenUsage()
        self.model: str | None = None
        self._scan()

    def _scan(self) -> None:
        decided = False
        for raw in reversed(_read_tail(self.path)):
            if not raw.strip():
                continue
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            ts = _iso(ev.get("timestamp"))
            if self.last_ts is None and ts is not None:
                self.last_ts = ts
            typ = ev.get("type")
            p = ev.get("payload") or {}
            if typ == "turn_context" and self.model is None:
                self.model = p.get("model")
            if typ == "event_msg" and p.get("type") == "token_count" \
                    and self.tokens.total == 0:
                self.tokens = _codex_tokens((p.get("info") or {}).get("total_token_usage"))
            if not decided:
                if typ == "event_msg" and p.get("type") in ("task_complete", "turn_aborted"):
                    self.finished = True
                    decided = True
                elif typ == "event_msg" and p.get("type") == "user_message":
                    self.activity = Activity.THINKING
                    decided = True
                elif typ == "response_item":
                    r = classify_codex_item(p)
                    if r is not None:
                        self.activity, self.tool, self.target = r
                        decided = True
            if decided and self.tokens.total and self.model:
                break


class CodexSessions:
    """Builds the live Codex sessions (with sub-agents) for the shelf."""

    def __init__(self, home: Path | None = None) -> None:
        self.home = home or codex_home()
        self._threads: dict[str, tuple[float, int, _CodexThread]] = {}
        self._titles: dict[str, str] = {}
        self._titles_key: tuple[float, int] | None = None

    def _load_titles(self) -> None:
        p = self.home / "session_index.jsonl"
        try:
            st = p.stat()
        except OSError:
            return
        key = (st.st_mtime, st.st_size)
        if key == self._titles_key:
            return
        titles: dict[str, str] = {}
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    if d.get("id") and d.get("thread_name"):
                        titles[d["id"]] = d["thread_name"]
        except OSError:
            return
        self._titles, self._titles_key = titles, key

    def _thread(self, p: Path) -> _CodexThread:
        try:
            st = p.stat()
            key = (st.st_mtime, st.st_size)
        except OSError:
            key = (0.0, 0)
        hit = self._threads.get(str(p))
        if hit and hit[:2] == key:
            return hit[2]
        t = _CodexThread(p)
        self._threads[str(p)] = (key[0], key[1], t)
        return t

    def sessions(self, now: float | None = None) -> list[TranscriptState]:
        now = time.time() if now is None else now
        from providers import _recent_rollouts   # shared newest-first scan
        recent = [p for p in _recent_rollouts(self.home / "sessions", limit=60)
                  if _mtime(p) >= now - ACTIVE_WINDOW_SECONDS]
        if not recent:
            return []
        self._load_titles()
        threads = [self._thread(p) for p in recent]
        by_id = {t.id: t for t in threads}
        children: dict[str, list[_CodexThread]] = defaultdict(list)
        tops: list[_CodexThread] = []
        for t in threads:
            if t.parent:
                children[t.parent].append(t)
            else:
                tops.append(t)
        # A parent quietly waiting on its agents has an old mtime of its own —
        # pull it back in when one of its children is live.
        for pid in children:
            if pid not in by_id:
                for p in self._find_thread_file(pid):
                    t = self._thread(p)
                    by_id[t.id] = t
                    if not t.parent:
                        tops.append(t)
        out: list[TranscriptState] = []
        for t in sorted(tops, key=lambda t: t.last_ts or 0, reverse=True)[:MAX_SESSIONS]:
            agents = []
            for c in sorted(children.get(t.id, []), key=lambda c: c.last_ts or 0, reverse=True):
                age = now - (c.last_ts or _mtime(c.path))
                if age > AGENT_ACTIVE_SECONDS:
                    continue
                agents.append(AgentState(
                    agent_id=f"codex:{c.id}",
                    activity=Activity.IDLE if c.finished else c.activity,
                    tool_name=c.target or c.tool,
                    is_stale=c.finished or age > AGENT_STALE_SECONDS))
                if len(agents) >= MAX_AGENTS_PER_SESSION:
                    break
            age = now - (t.last_ts or _mtime(t.path))
            if age > ACTIVE_WINDOW_SECONDS and not agents:
                continue
            busy_children = any(not a.is_stale for a in agents)
            stale = (t.finished and not busy_children) or (age > STALE_SECONDS and not busy_children)
            activity = t.activity
            if t.finished and busy_children:
                activity = Activity.PLANNING   # waiting on its sub-agents
            st = TranscriptState(
                activity=Activity.IDLE if stale else activity,
                tool_name=t.tool,
                transcript_path=t.path,
                last_event_ts=t.last_ts,
                session_id=f"codex:{t.id}",
                cwd=t.cwd,
                project_name=self._titles.get(t.id) or _base(t.cwd) or "Codex",
                target=t.target,
                is_stale=stale,
                agents=agents,
                tokens=t.tokens,
            )
            st.provider = "codex"
            out.append(st)
        return out

    def _find_thread_file(self, thread_id: str) -> list[Path]:
        try:
            return list((self.home / "sessions").glob(f"*/*/*/rollout-*{thread_id}.jsonl"))[:1]
        except OSError:
            return []


# --- Codex tokens over the 5h / 7d windows ---------------------------------

class CodexTokenWindows:
    """Codex "work" tokens (fresh input + output) over the last 5h and 7d,
    summed from every turn's ``last_token_usage``. Per-file cache keyed by
    (mtime, size) so only files that changed are re-read."""

    def __init__(self, home: Path | None = None) -> None:
        self.home = home or codex_home()
        self._cache: dict[str, tuple[float, int, list[tuple[float, int]]]] = {}

    def _events(self, p: Path) -> list[tuple[float, int]]:
        try:
            st = p.stat()
        except OSError:
            return []
        hit = self._cache.get(str(p))
        if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
            return hit[2]
        ev: list[tuple[float, int]] = []
        try:
            with open(p, "rb") as f:
                for raw in f:
                    if b'"token_count"' not in raw:
                        continue
                    try:
                        e = json.loads(raw)
                    except ValueError:
                        continue
                    info = (e.get("payload") or {}).get("info") or {}
                    w = _codex_turn_work(info.get("last_token_usage"))
                    ts = _iso(e.get("timestamp"))
                    if w and ts:
                        ev.append((ts, w))
        except OSError:
            return []
        self._cache[str(p)] = (st.st_mtime, st.st_size, ev)
        return ev

    def windows(self, now: float | None = None) -> tuple[int, int]:
        now = time.time() if now is None else now
        cut7, cut5 = now - 7 * 86400, now - 5 * 3600
        w5 = w7 = 0
        sessions = self.home / "sessions"
        for p in sessions.glob("*/*/*/rollout-*.jsonl"):
            if _mtime(p) < cut7:
                continue
            for ts, w in self._events(p):
                if ts >= cut7:
                    w7 += w
                    if ts >= cut5:
                        w5 += w
        return w5, w7


# ---------------------------------------------------------------------------
# Antigravity
# ---------------------------------------------------------------------------

_AG_CALL = re.compile(rb"call_\d+\x12.([A-Za-z_][A-Za-z0-9_\-]+)\x1a", re.S)
_AG_JSON = re.compile(rb"\{\"[A-Za-z_]+\"\s*:")


def _ag_args(blob: bytes, start: int) -> dict:
    m = _AG_JSON.search(blob, start)
    if not m:
        return {}
    s = blob[m.start():]
    depth, end, in_str, esc = 0, None, False, False
    for i, ch in enumerate(s[:200000]):
        if in_str:
            if esc:
                esc = False
            elif ch == 0x5C:
                esc = True
            elif ch == 0x22:
                in_str = False
        elif ch == 0x22:
            in_str = True
        elif ch == 0x7B:
            depth += 1
        elif ch == 0x7D:
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    if end is None:
        return {}
    try:
        d = json.loads(s[:end].decode("utf-8", "replace"))
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def antigravity_step_activity(step_type: int, blob: bytes | None
                              ) -> tuple[Activity, str | None, str | None] | None:
    """One Antigravity step -> (activity, tool, target), None if uninformative."""
    if step_type == 132 and blob:
        m = _AG_CALL.search(blob)
        if not m:
            return Activity.CODING, None, None
        name = m.group(1).decode("ascii", "replace")
        act, target = classify_antigravity_tool(name, _ag_args(blob, m.end()))
        return act, name, target
    if step_type in (14, 15):      # user input / model response
        return Activity.THINKING, None, None
    if step_type == 101:           # planner hand-off
        return Activity.PLANNING, None, None
    return None


def _ro(db: Path) -> sqlite3.Connection:
    uri = "file:" + str(db).replace("\\", "/") + "?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=0.5)


def _ag_time(s: str | None) -> float | None:
    if not s or s.startswith("0001"):
        return None
    s = str(s).replace(" ", "T", 1)
    # Python's fromisoformat accepts at most 6 fractional digits.
    s = re.sub(r"(\.\d{6})\d+", r"\1", s)
    return _iso(s)


def _workspace_name(uris: str | None) -> str | None:
    try:
        lst = json.loads(uris or "[]")
    except ValueError:
        return None
    if not lst:
        return None
    return _base(unquote(urlparse(lst[0]).path))


class AntigravitySessions:
    def __init__(self, home: Path | None = None) -> None:
        self.home = home or antigravity_home()
        self._step_cache: dict[str, tuple[float, tuple]] = {}

    def _summaries(self, since: float) -> list[dict]:
        db = self.home / "conversation_summaries.db"
        if not db.exists():
            return []
        try:
            con = _ro(db)
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "select conversation_id, title, step_count, last_modified_time, "
                "workspace_uris, status, agent_name, parent_conversation_id, "
                "not_fully_idle, killed from conversation_summaries "
                "order by last_modified_time desc limit 80").fetchall()
            con.close()
        except sqlite3.Error:
            return []
        out = []
        for r in rows:
            d = dict(r)
            d["ts"] = _ag_time(d.get("last_modified_time"))
            conv_db = self.home / "conversations" / f"{d['conversation_id']}.db"
            # The summary row can lag the conversation's own database.
            d["ts"] = max(d["ts"] or 0, _mtime(conv_db)) or None
            if d["ts"] and d["ts"] >= since and str(d.get("killed")).lower() not in ("1", "true"):
                out.append(d)
        return out

    def _last_step(self, cid: str) -> tuple:
        db = self.home / "conversations" / f"{cid}.db"
        mt = _mtime(db)
        hit = self._step_cache.get(cid)
        if hit and hit[0] == mt:
            return hit[1]
        res: tuple = (Activity.THINKING, None, None)
        try:
            con = _ro(db)
            rows = con.execute("select step_type, metadata from steps "
                               "order by idx desc limit 6").fetchall()
            con.close()
            for st, blob in rows:
                r = antigravity_step_activity(int(st or 0), blob)
                if r is not None:
                    res = r
                    break
        except sqlite3.Error:
            pass
        self._step_cache[cid] = (mt, res)
        return res

    def sessions(self, now: float | None = None) -> list[TranscriptState]:
        now = time.time() if now is None else now
        rows = self._summaries(now - ACTIVE_WINDOW_SECONDS)
        by_parent: dict[str, list[dict]] = defaultdict(list)
        tops = []
        for d in rows:
            if d.get("parent_conversation_id"):
                by_parent[d["parent_conversation_id"]].append(d)
            else:
                tops.append(d)
        known = {d["conversation_id"] for d in tops}
        missing = [pid for pid in by_parent if pid not in known]
        if missing:
            for d in self._summaries(0):
                if d["conversation_id"] in missing:
                    tops.append(d)
        out: list[TranscriptState] = []
        for d in sorted(tops, key=lambda d: d["ts"] or 0, reverse=True)[:MAX_SESSIONS]:
            cid = d["conversation_id"]
            agents = []
            for c in sorted(by_parent.get(cid, []), key=lambda c: c["ts"] or 0, reverse=True):
                age = now - (c["ts"] or 0)
                if age > AGENT_ACTIVE_SECONDS:
                    continue
                act, tool, target = self._last_step(c["conversation_id"])
                agents.append(AgentState(
                    agent_id=f"ag:{c['conversation_id']}",
                    activity=act,
                    tool_name=(c.get("agent_name") or "agent")
                    + (f" · {target}" if target else ""),
                    is_stale=age > AGENT_STALE_SECONDS))
                if len(agents) >= MAX_AGENTS_PER_SESSION:
                    break
            age = now - (d["ts"] or 0)
            busy_children = any(not a.is_stale for a in agents)
            running = str(d.get("not_fully_idle")).lower() in ("1", "true") \
                or "RUNNING" in str(d.get("status") or "")
            stale = age > STALE_SECONDS and not busy_children and not running
            act, tool, target = self._last_step(cid)
            st = TranscriptState(
                activity=Activity.IDLE if stale else act,
                tool_name=tool,
                transcript_path=self.home / "conversations" / f"{cid}.db",
                last_event_ts=d["ts"],
                session_id=f"ag:{cid}",
                cwd=None,
                project_name=(d.get("title") or _workspace_name(d.get("workspace_uris"))
                              or "Antigravity"),
                target=target,
                is_stale=stale,
                agents=agents,
                tokens=TokenUsage(),
            )
            st.provider = "antigravity"
            out.append(st)
        return out


# ---------------------------------------------------------------------------
# Monthly stats (Stats page)
# ---------------------------------------------------------------------------

def _local(ts: float) -> datetime:
    return datetime.fromtimestamp(ts)


def _streaks(days: set) -> tuple[int, int]:
    """(current, best) runs of consecutive active days."""
    if not days:
        return 0, 0
    from datetime import date, timedelta
    best = run = 0
    prev = None
    for d in sorted(days):
        run = run + 1 if prev is not None and d - prev == timedelta(days=1) else 1
        best = max(best, run)
        prev = d
    today = date.today()
    cur = 0
    d = today if today in days else today - timedelta(days=1)
    while d in days:
        cur += 1
        d -= timedelta(days=1)
    return cur, best


def _empty_stats() -> dict:
    return {"sessions": 0, "tokens": 0, "models": Counter(), "activity": Counter(),
            "heat": [[0] * 24 for _ in range(7)], "days": set(), "streak": (0, 0),
            "steps": 0, "busiest_day": None}


def codex_month_stats(home: Path | None = None, now: float | None = None) -> dict:
    """This month's Codex numbers: sessions, tokens, tokens by model, activity
    mix (tool calls), a weekday x hour heatmap of turns, and active-day streak."""
    home = home or codex_home()
    now = time.time() if now is None else now
    today = _local(now)
    out = _empty_stats()
    sessions = home / "sessions"
    # Streak: a day folder with a rollout is an active day (cheap, all history).
    try:
        from datetime import date
        for y in sessions.iterdir():
            for m in y.iterdir():
                for d in m.iterdir():
                    try:
                        if any(d.glob("rollout-*.jsonl")):
                            out["days"].add(date(int(y.name), int(m.name), int(d.name)))
                    except ValueError:
                        continue
    except OSError:
        pass
    out["streak"] = _streaks(out["days"])
    per_day: Counter = Counter()
    month_dir = sessions / f"{today.year:04d}" / f"{today.month:02d}"
    for p in month_dir.glob("*/rollout-*.jsonl"):
        model = None
        top = True
        try:
            with open(p, "rb") as f:
                for i, raw in enumerate(f):
                    if i == 0:
                        try:
                            top = not (json.loads(raw).get("payload") or {}).get("parent_thread_id")
                        except ValueError:
                            pass
                        continue
                    if b'"turn_context"' in raw[:200]:
                        try:
                            model = (json.loads(raw).get("payload") or {}).get("model") or model
                        except ValueError:
                            pass
                        continue
                    if b'"token_count"' in raw:
                        try:
                            e = json.loads(raw)
                        except ValueError:
                            continue
                        w = _codex_turn_work(((e.get("payload") or {}).get("info") or {})
                                             .get("last_token_usage"))
                        ts = _iso(e.get("timestamp"))
                        if w and ts:
                            out["tokens"] += w
                            out["models"][model or "unknown"] += w
                            lt = _local(ts)
                            out["heat"][lt.weekday()][lt.hour] += 1
                            per_day[lt.date()] += w
                        continue
                    if b'"response_item"' in raw[:120] and (
                            b'_call"' in raw[:400] or b'"reasoning"' in raw[:400]):
                        try:
                            pl = json.loads(raw).get("payload") or {}
                        except ValueError:
                            continue
                        r = classify_codex_item(pl)
                        if r is not None:
                            out["activity"][r[0]] += 1
        except OSError:
            continue
        if top:
            out["sessions"] += 1
    if per_day:
        out["busiest_day"] = max(per_day.items(), key=lambda kv: kv[1])
    return out


def antigravity_month_stats(home: Path | None = None, now: float | None = None) -> dict:
    """This month's Antigravity numbers: conversations, steps, activity mix
    (tool calls), a weekday x hour heatmap of conversation activity, streak."""
    home = home or antigravity_home()
    now = time.time() if now is None else now
    today = _local(now)
    out = _empty_stats()
    db = home / "conversation_summaries.db"
    if not db.exists():
        return out
    try:
        con = _ro(db)
        rows = con.execute("select conversation_id, step_count, last_modified_time, "
                           "last_user_input_time, parent_conversation_id "
                           "from conversation_summaries").fetchall()
        con.close()
    except sqlite3.Error:
        return out
    per_day: Counter = Counter()
    for cid, steps, lm, lu, parent in rows:
        for t in (_ag_time(lm), _ag_time(lu)):
            if t:
                out["days"].add(_local(t).date())
        ts = _ag_time(lm)
        if not ts:
            continue
        lt = _local(ts)
        if (lt.year, lt.month) != (today.year, today.month):
            continue
        if not parent:
            out["sessions"] += 1
        out["steps"] += int(steps or 0)
        per_day[lt.date()] += int(steps or 0)
        conv = home / "conversations" / f"{cid}.db"
        try:
            c = _ro(conv)
            for st, blob in c.execute("select step_type, metadata from steps "
                                      "where step_type in (132, 15)"):
                r = antigravity_step_activity(int(st or 0), blob)
                if r is not None:
                    out["activity"][r[0]] += 1
            c.close()
        except sqlite3.Error:
            pass
        mod_t = _mtime(conv) or ts
        for t in (ts, _ag_time(lu), mod_t):
            if t and _local(t).month == today.month:
                lt2 = _local(t)
                out["heat"][lt2.weekday()][lt2.hour] += 1
    out["streak"] = _streaks(out["days"])
    if per_day:
        out["busiest_day"] = max(per_day.items(), key=lambda kv: kv[1])
    return out
