"""Codex / Antigravity usage parsing (providers.py) — no tools needed."""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import providers as P  # noqa: E402

NOW = 1_790_000_000.0


def test_codex_windows_labels_and_reset():
    rl = {"primary": {"used_percent": 19.0, "window_minutes": 300, "resets_at": NOW + 600},
          "secondary": {"used_percent": 21.4, "window_minutes": 10080, "resets_at": NOW + 86400}}
    w = P.parse_codex_rate_limits(rl, NOW)
    assert [(x.label, x.used_pct) for x in w] == [("SESSION (5h)", 19), ("WEEKLY (7d)", 21)]
    assert w[0].reset_minutes(NOW) == 10


def test_codex_window_already_reset_shows_zero():
    rl = {"primary": {"used_percent": 80, "window_minutes": 300, "resets_at": NOW - 5}}
    w = P.parse_codex_rate_limits(rl, NOW)
    assert w[0].used_pct == 0 and w[0].resets_at is None


def test_codex_reader_reads_newest_rollout(tmp_path: Path):
    day = tmp_path / "sessions" / "2026" / "12" / "01"
    day.mkdir(parents=True)
    ev = {"type": "event_msg", "payload": {"type": "token_count", "rate_limits": {
        "plan_type": "plus",
        "primary": {"used_percent": 42, "window_minutes": 300, "resets_at": time.time() + 900}}}}
    (day / "rollout-a.jsonl").write_text('{"type":"session_meta"}\n' + json.dumps(ev) + "\n")
    snap = P.CodexReader(tmp_path).read()
    assert snap.installed and snap.online
    assert snap.plan == "Plus"
    assert snap.windows[0].used_pct == 42
    assert snap.activity() == "working"


def test_codex_missing_home(tmp_path: Path):
    snap = P.CodexReader(tmp_path / "nope").read()
    assert not snap.installed and snap.activity() == "off"


def test_antigravity_groups_by_vendor():
    status = {"userStatus": {
        "userTier": {"name": "Google AI Pro"},
        "cascadeModelConfigData": {"clientModelConfigs": [
            {"label": "Gemini 4 Neon (High)",
             "quotaInfo": {"remainingFraction": 0.78, "resetTime": "2027-01-15T08:00:00Z"}},
            {"label": "Gemini 4 Carbon (Low)",
             "quotaInfo": {"remainingFraction": 0.5, "resetTime": "2027-01-15T07:00:00Z"}},
            {"label": "Claude Sonnet (Medium)", "quotaInfo": {"resetTime": "2027-01-15T08:00:00Z"}},
            {"label": "No quota model"},
        ]}}}
    plan, wins = P.parse_antigravity_status(status, NOW)
    assert plan == "Google AI Pro"
    by = {w.label: w for w in wins}
    assert by["GEMINI"].used_pct == 50                 # most-used model wins
    assert by["CLAUDE"].used_pct == 100                # missing fraction = empty pool
    assert by["GEMINI"].resets_at == P._parse_iso("2027-01-15T07:00:00Z")  # soonest
    assert [w.label for w in wins] == ["GEMINI", "CLAUDE"]


def test_antigravity_quota_summary_has_5h_and_weekly_per_group():
    summary = {"response": {"groups": [
        {"displayName": "Gemini Models", "buckets": [
            {"bucketId": "gemini-weekly", "window": "weekly", "remainingFraction": 0.94,
             "resetTime": "2027-01-20T12:00:00Z"},
            {"bucketId": "gemini-5h", "window": "5h", "remainingFraction": 0.78,
             "resetTime": "2027-01-15T10:00:00Z"}]},
        {"displayName": "Claude and GPT models", "buckets": [
            {"window": "weekly", "remainingFraction": 1},
            {"window": "5h"}]},
    ]}}
    wins = P.parse_antigravity_quota_summary(summary, NOW)
    assert [(w.label, w.used_pct) for w in wins] == [
        ("GEMINI · SESSION (5h)", 22), ("GEMINI · WEEKLY (7d)", 6),
        ("CLAUDE + GPT · SESSION (5h)", 100), ("CLAUDE + GPT · WEEKLY (7d)", 0)]
    assert wins[1].resets_at == P._parse_iso("2027-01-20T12:00:00Z")
