"""Test-wide setup.

AGENTMETER: a Dashboard built in a test must not read the real machine's
Codex / Antigravity usage (it would add cards and change window sizes the
layout tests measure), so the provider poller is switched off here.
"""

import os

os.environ.setdefault("AGENTMETER_NO_PROVIDERS", "1")
