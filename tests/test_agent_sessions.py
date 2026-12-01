"""Codex / Antigravity sessions, activity classification and limit alerts."""

import json
import os
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import agent_sessions as A  # noqa: E402
import providers as P  # noqa: E402
from transcript import Activity  # noqa: E402


# --- classification ---------------------------------------------------------

def test_commands():
    assert A.classify_command("Get-Content src/app.py")[0] == Activity.READING
    assert A.classify_command("rg TODO src")[0] == Activity.READING
    assert A.classify_command("git status")[0] == Activity.READING
    assert A.classify_command("npm run build")[0] == Activity.CODING
    assert A.classify_command("curl https://example.com")[0] == Activity.SEARCHING
    assert A.classify_command(["bash", "-lc", "cat README.md"])[0] == Activity.READING


def test_codex_items():
    patch = {"type": "custom_tool_call", "name": "apply_patch",
             "input": "*** Begin Patch\n*** Update File: src/billing/invoice.py\n@@"}
    assert A.classify_codex_item(patch) == (Activity.CODING, "apply_patch", "invoice.py")
    mcp = {"type": "function_call", "namespace": "mcp__github__", "name": "list_issues",
           "arguments": "{}"}
    assert A.classify_codex_item(mcp)[0] == Activity.INTEGRATING
    assert A.classify_codex_item(mcp)[2] == "github/list_issues"
    agent = {"type": "function_call", "namespace": "collaboration", "name": "spawn_agent",
             "arguments": json.dumps({"task_name": "ux_ui"})}
    assert A.classify_codex_item(agent)[:1] == (Activity.PLANNING,)
    code = {"type": "custom_tool_call", "name": "exec",
            "input": 'await tools.exec_command({cmd:"Get-ChildItem -Force"})'}
    assert A.classify_codex_item(code)[0] == Activity.READING
    assert A.classify_codex_item({"type": "reasoning"})[0] == Activity.THINKING
    assert A.classify_codex_item({"type": "message", "role": "user"}) is None
    web = {"type": "web_search_call", "action": {"query": "qt layouts"}}
    assert A.classify_codex_item(web) == (Activity.SEARCHING, "web_search", "qt layouts")


def test_antigravity_tools():
    assert A.classify_antigravity_tool("view_file", {"AbsolutePath": "C:\\a\\b.py"}) \
        == (Activity.READING, "b.py")
    assert A.classify_antigravity_tool("write_to_file", {"TargetFile": "/x/y.ts"}) \
        == (Activity.CODING, "y.ts")
    assert A.classify_antigravity_tool("invoke_subagent", {})[0] == Activity.PLANNING
    assert A.classify_antigravity_tool("search_web", {"query": "x"})[0] == Activity.SEARCHING
    assert A.classify_antigravity_tool("run_command",
                                       {"CommandLine": "git log -5"})[0] == Activity.READING


def test_antigravity_step_blob():
    blob = (b"\x00\x12\x05call_123\x12\x0cview_file\x1a\x20"
            b'{"AbsolutePath":"C:\\\\p\\\\main.py"}\x00')
    blob = b"xx call_123\x12\x09view_file\x1a\x20" + b'{"AbsolutePath":"C:\\\\p\\\\main.py"}'
    act, tool, target = A.antigravity_step_activity(132, blob)
    assert (act, tool, target) == (Activity.READING, "view_file", "main.py")
    assert A.antigravity_step_activity(15, None)[0] == Activity.THINKING


# --- Codex sessions from rollout files ---------------------------------------

def _rollout(day: Path, tid: str, events: list, parent: str | None = None) -> Path:
    p = day / f"rollout-2026-12-01T10-00-00-{tid}.jsonl"
    meta = {"type": "session_meta", "payload": {"id": tid, "cwd": "C:/code/app",
                                                "parent_thread_id": parent}}
    p.write_text("\n".join(json.dumps(e) for e in [meta] + events) + "\n", encoding="utf-8")
    return p


def _ts(offset: float = 0) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(time.time() + offset, timezone.utc).isoformat()


def test_codex_sessions_with_subagent(tmp_path: Path):
    day = tmp_path / "sessions" / "2026" / "12" / "01"
    day.mkdir(parents=True)
    tok = {"type": "event_msg", "timestamp": _ts(-5), "payload": {"type": "token_count", "info": {
        "total_token_usage": {"input_tokens": 1000, "cached_input_tokens": 600,
                              "output_tokens": 50},
        "last_token_usage": {"input_tokens": 200, "cached_input_tokens": 100,
                             "output_tokens": 10}}}}
    patch = {"type": "response_item", "timestamp": _ts(-1), "payload": {
        "type": "custom_tool_call", "name": "apply_patch",
        "input": "*** Update File: src/main.py\n"}}
    _rollout(day, "T1", [tok, patch])
    _rollout(day, "T2", [{"type": "response_item", "timestamp": _ts(-2),
                          "payload": {"type": "reasoning"}}], parent="T1")
    (tmp_path / "session_index.jsonl").write_text(
        json.dumps({"id": "T1", "thread_name": "Fix billing"}) + "\n", encoding="utf-8")
    states = A.CodexSessions(tmp_path).sessions()
    assert len(states) == 1
    s = states[0]
    assert s.provider == "codex"
    assert s.project_name == "Fix billing"
    assert s.activity == Activity.CODING and s.target == "main.py"
    assert s.tokens.input == 400 and s.tokens.output == 50 and s.tokens.cache_read == 600
    assert len(s.agents) == 1 and s.agents[0].activity == Activity.THINKING
    assert A.CodexTokenWindows(tmp_path).windows() == (110, 110)


def test_codex_finished_session_is_idle(tmp_path: Path):
    day = tmp_path / "sessions" / "2026" / "12" / "01"
    day.mkdir(parents=True)
    _rollout(day, "T9", [{"type": "event_msg", "timestamp": _ts(-1),
                          "payload": {"type": "task_complete"}}])
    s = A.CodexSessions(tmp_path).sessions()[0]
    assert s.is_stale and s.activity == Activity.IDLE


# --- Antigravity sessions from its databases ----------------------------------

def test_antigravity_sessions(tmp_path: Path):
    con = sqlite3.connect(tmp_path / "conversation_summaries.db")
    con.execute("create table conversation_summaries (conversation_id text, title text, "
                "step_count int, last_modified_time text, workspace_uris text, status text, "
                "agent_name text, parent_conversation_id text, not_fully_idle numeric, "
                "killed numeric, last_user_input_time text)")
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f+00:00")
    con.execute("insert into conversation_summaries values ('C1','Landing page',5,?,"
                "'[\"file:///c%3A/code/site\"]','CASCADE_RUN_STATUS_IDLE','','',1,0,?)",
                (now, now))
    con.execute("insert into conversation_summaries values ('C2','',2,?,'[]','','browser',"
                "'C1',0,0,?)", (now, now))
    con.commit()
    con.close()
    (tmp_path / "conversations").mkdir()
    c = sqlite3.connect(tmp_path / "conversations" / "C1.db")
    c.execute("create table steps (idx int, step_type int, metadata blob)")
    c.execute("insert into steps values (1, 132, ?)",
              (b"call_1\x12\x0bsearch_web\x1a\x10" + b'{"query":"pricing"}',))
    c.commit()
    c.close()
    states = A.AntigravitySessions(tmp_path).sessions()
    assert len(states) == 1
    s = states[0]
    assert s.provider == "antigravity" and s.project_name == "Landing page"
    assert s.activity == Activity.SEARCHING and s.target == "pricing"
    assert len(s.agents) == 1


# --- alerts -------------------------------------------------------------------

def _snap(pct, label="SESSION (5h)", fresh=False):
    s = P.ProviderSnapshot("codex", installed=True, online=True)
    s.windows = [P.ProviderWindow(label, pct, None if fresh else time.time() + 600, fresh)]
    return s


def test_alerts_edge_triggered():
    a = P.ProviderAlerts()
    kw = dict(enabled=True, session_threshold=80, weekly_threshold=70)
    assert a.observe(_snap(85), **kw) == []          # primes silently
    assert [e.kind for e in a.observe(_snap(50), **kw)] == ["reset"]   # was >= 75
    assert a.observe(_snap(60), **kw) == []
    ev = a.observe(_snap(82), **kw)
    assert [e.kind for e in ev] == ["approaching"]
    assert a.observe(_snap(84), **kw) == []          # no repeat
    assert [e.kind for e in a.observe(_snap(100), **kw)] == ["reached"]
    assert [e.kind for e in a.observe(_snap(0, fresh=True), **kw)] == ["reset"]
