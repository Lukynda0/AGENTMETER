<p align="center">
  <img src="assets/agentmeter/icon.png" width="96" alt="AGENTMETER icon: a gauge in three colours, one per tool">
</p>

<h1 align="center">AGENTMETER</h1>

<p align="center">
  <b>One desktop dashboard for your AI coding agents — Claude Code, OpenAI Codex and Google Antigravity.</b><br>
  Live usage limits, every running session with its own animated pet, alerts and stats.<br>
  <b>Windows only for now.</b>
</p>

<p align="center">
  <img src="assets/agentmeter/dashboard.png" width="440"
       alt="AGENTMETER dashboard: Claude, Codex and Antigravity cards, each with its own live sessions, mascots and limit bars">
</p>

> AGENTMETER is built on the code of [Clawdmeter](https://github.com/weltern/Clawdmeter),
> a Claude Code usage dashboard, and extends it to track Codex and Antigravity
> as equals of Claude Code. See [Credits](#credits).

## Contents

- [What it shows](#what-it-shows)
- [Pets](#pets)
- [Views](#views) · [Stats](#stats) · [Alerts](#alerts)
- [Settings](#settings)
- [Where the data comes from](#where-the-data-comes-from)
- [Download](#download) · [Run from source](#run-from-source) · [Build](#build)
- [Credits](#credits) · [License](#license--disclaimers)

## What it shows

Each tool gets the **same card** — a coloured header, its pets, full-size limit
bars with reset countdowns — and every card can be switched off.

| | Claude Code | OpenAI Codex | Google Antigravity |
|---|:-:|:-:|:-:|
| Usage limits with reset countdown | 5h + weekly (+ per-model limits) | 5h + weekly | 5h + weekly per model group (Gemini / Claude + GPT) |
| One pet per live session, with its title | Clawd | your Codex pets | Orbi |
| Live activity — CODING / READING / THINKING / SEARCHING / PLANNING / INTEGRATING — and what it's acting on | ✓ | ✓ | ✓ |
| Sub-agents as small pets under their session | ✓ | ✓ | ✓ |
| Token totals beside the bars + per-session breakdown on hover | ✓ | ✓ | — *(not stored locally)* |
| Approaching / reached / reset alerts | ✓ | ✓ | ✓ |
| Compact list, mini readout, tray tooltip | ✓ | ✓ | ✓ |
| Stats: sessions, streak, busiest day, activity mix, heatmap | ✓ + value at API prices | ✓ + tokens by model | ✓ + agent steps |

When several cards share the window, each card's bars sit side by side so
every card keeps room for its pets.

Prefer the agents next to each other? Switch **Settings → Display → AI tools →
Layout** to **Agents side by side, limits below**: every tool's pets get a
column, and all the limits are listed underneath.

<p align="center">
  <img src="assets/agentmeter/dashboard_columns.png" width="600"
       alt="Agents side by side: Claude, Codex and Antigravity pets in three columns with all limits below">
</p>

Turn tools you don't use off in **Settings → Display → AI tools** and the rest
get the space:

<p align="center">
  <img src="assets/agentmeter/dashboard_noclaude.png" width="380"
       alt="Claude switched off: the Codex and Antigravity cards with large pets and sub-agent pets">
</p>

Past 100 % on Claude's paid usage credits, a bar restarts in red and its title
gains an **OVERAGE** tag, so 20 % over reads `120%`.

## Pets

Every live session gets the pet of the tool it runs in. The pet acts out what
that session is doing — working, reading, thinking, searching, planning, a
little jump when a turn finishes, worried near the limit, knocked out at 100 %,
dimmed when idle — glows in the colour of its activity, and **looks at your
cursor** when it is nearby. The line under its title says what it is working
on: the file it edits, the command it runs, the query it searches.

- **Claude Code — Clawd**, Anthropic's pixel mascot.
- **OpenAI Codex — your Codex pets.** AGENTMETER reads them from the Codex app
  installed on your PC (Codex, Dewey, Hoots, Rocky, Seedy, Stacky, …) or from a
  custom pet you hatched into `~/.codex/pets/`. Pick one in **Settings →
  Display → AI tools**. The artwork is not bundled with AGENTMETER.
- **Google Antigravity — Orbi**, an original floating orb drawn for
  AGENTMETER:

<p align="center">
  <img src="assets/agentmeter/orbi.gif" width="120" alt="Orbi idling, working and jumping">
  &nbsp;
  <img src="assets/agentmeter/orbi.png" alt="Orbi's states: idle, working, thinking, done, limit hit">
</p>

## Views

Three sizes; the title-bar buttons switch between them and the app remembers
the last one.

- **Full** — the cards above.
- **Compact** — a slim always-on-top list: every limit of every tool, then one
  row per live session (pet, title, tokens, activity).
- **Mini** — a tiny always-on-top chip with every limit; its mascot slot shows
  the pet of whichever tool was active last.

<p align="center">
  <img src="assets/agentmeter/compact.png" width="360" alt="Compact view: limits and sessions of all three tools in one list">
  &nbsp;
  <img src="assets/agentmeter/mini.png" width="300" alt="Mini view: every limit from all three tools, with Orbi as the most recently active tool">
</p>

Hover the **tray icon** for a one-glance readout of every tool.

## Stats

The chart icon in the left rail opens the Stats page:

- **Claude** — what your subscription is worth at API prices (this month and
  lifetime, break-even day), extra-usage spend, cache savings, time to the
  weekly cap, streaks, value by model and project, code by language, activity
  mix, this week vs last, value per day and a weekday × hour heatmap.
- **Codex** — sessions this month, current and best streak, tokens this month
  and by model, busiest day, activity mix and heatmap.
- **Antigravity** — conversations this month, streak, agent steps, busiest day,
  activity mix and heatmap.

<p align="center">
  <img src="assets/agentmeter/stats_codex.png" width="380" alt="Stats: Codex section">
  &nbsp;
  <img src="assets/agentmeter/stats_antigravity.png" width="380" alt="Stats: Antigravity section">
</p>

## Alerts

For every tool, AGENTMETER can tell you when a limit is **approaching** (your
own threshold for the 5-hour and the weekly window), when it **hits 100 %**,
and when it **resets** so you can carry on. For Claude it also tells you when
your sign-in stops working. Each alert fires once per crossing.

Alerts arrive as a themed **Windows toast** (with the tool's pet, an optional
sound and an optional pop of the window) and/or as a **push notification** to
any number of channels: [ntfy](https://ntfy.sh), Telegram, Discord, Slack,
Pushover, Gotify or a generic JSON webhook.

## Settings

- **General** — always on top, auto-hiding title bar, quit on close, start at
  sign-in, update checks, Start-menu shortcut.
- **Display** — sessions and sub-agents on/off, token figures on/off,
  **AI tools** (show Claude / Codex / Antigravity, choose the Codex pet, the
  layout),
  Claude's extra per-model limits.
- **Appearance** — the **Agentmeter** dark and light themes (default), 16 more
  presets, follow-the-system mode, and a custom theme editor with an eyedropper
  and contrast checker.
- **Connection** — Claude credentials, automatic token refresh, polling
  interval and idle back-off.
- **Notifications** — the alerts and channels above.

<p align="center">
  <img src="assets/agentmeter/settings.png" width="380" alt="Settings → Display with the AI tools section">
</p>

## Where the data comes from

Everything except Claude's usage limits is read **locally**; there are no
extra logins or API keys.

| Tool | Limits | Sessions, activity, tokens |
|---|---|---|
| **Claude Code** | Anthropic's usage endpoint, with your Claude Code sign-in (`~/.claude/.credentials.json`) | Claude Code transcripts in `~/.claude/projects` |
| **Codex** | the `rate_limits` Codex records in its session logs after each turn (`~/.codex/sessions/**/rollout-*.jsonl`) | the same logs (last tool call, `parent_thread_id` for sub-agents, `token_count` events); titles from `~/.codex/session_index.jsonl` |
| **Antigravity** | `RetrieveUserQuotaSummary` (5h + weekly per model group) on Antigravity's own language server on `127.0.0.1` (found via `~/.gemini/antigravity/daemon/hub_*.json`) — **Antigravity must be running** | `~/.gemini/antigravity/conversation_summaries.db` and each conversation's step database |

## Download

Get `AGENTMETER.exe` from [Releases](https://github.com/Lukynda0/AGENTMETER/releases)
— one self-contained file, nothing to install. Each release lists its SHA-256.

The build is not code-signed, so Windows SmartScreen asks the first time:
click **More info → Run anyway**. AGENTMETER checks this repository for new
releases (Settings → General → Updates) and offers them from the tray menu.

Coming from Clawdmeter? On its first launch AGENTMETER copies your Clawdmeter
settings and usage history once; after that the two keep separate settings. It
takes over Clawdmeter's run-at-sign-in entry and Start-menu shortcut, and can
run beside it.

## Run from source

```powershell
py -3 -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
.\.venv\Scripts\python src\main.py
```

Add `--mock` to see every tool, pet and state with synthetic data.

## Build

```powershell
.\build.ps1
```

Produces `dist\AGENTMETER.exe` and its `.sha256`. Tests: `pip install pytest`,
then `python -m pytest tests/`. The app icon and Orbi are generated by
`tools/make_icon.py` and `tools/make_antigravity_pet.py`.

## Credits

- **Clawdmeter** desktop app by Nick Welter (@weltern) —
  <https://github.com/weltern/Clawdmeter>. AGENTMETER started from its code.
- **Original Clawdmeter** concept, firmware and daemon by Hermann Björgvin
  (@HermannBjorgvin) — <https://github.com/HermannBjorgvin/Clawdmeter>.
- **Clawd** pixel art from <https://claudepix.vercel.app>; the Clawd character
  is © Anthropic PBC.
- **Codex pets** are OpenAI's and are read from your own Codex install.
- **Icons** — Font Awesome Free.

## License & disclaimers

The source code is MIT licensed ([LICENSE](LICENSE)). The Clawd sprites
(`assets/sprites/`) are © Anthropic PBC and not covered by the MIT License;
see [NOTICE](NOTICE). Orbi and the AGENTMETER icon are original and MIT
licensed. The README screenshots show the app rendering the Codex app's default
pet, whose artwork is OpenAI's.

AGENTMETER is an unofficial, independent project, not affiliated with,
endorsed by, or sponsored by Anthropic, OpenAI or Google. "Claude" and "Clawd"
are trademarks of Anthropic PBC; "Codex" and "OpenAI" of OpenAI; "Antigravity",
"Gemini" and "Google" of Google LLC — used for identification only.
