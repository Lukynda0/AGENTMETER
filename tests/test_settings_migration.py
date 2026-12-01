"""AGENTMETER copies Clawdmeter's settings once, then keeps its own."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QSettings  # noqa: E402

import app_settings  # noqa: E402


def test_migrates_once_and_keeps_own_values(tmp_path, monkeypatch):
    new_ini = str(tmp_path / "new.ini")
    old = QSettings(str(tmp_path / "old.ini"), QSettings.IniFormat)
    old.setValue("ui/theme", "Nord")
    old.setValue("poll/interval_seconds", 120)
    old.setValue("updates/skip_version", "9.9.9")
    old.sync()
    monkeypatch.setattr(app_settings, "_settings",
                        lambda: QSettings(new_ini, QSettings.IniFormat))
    new = app_settings._settings()
    new.setValue("poll/interval_seconds", 30)    # AGENTMETER's own value wins
    new.sync()

    assert app_settings.migrate_from_clawdmeter(old) == 1
    new = app_settings._settings()
    assert new.value("ui/theme") == "Nord"
    assert int(new.value("poll/interval_seconds")) == 30
    assert not new.contains("updates/skip_version")

    # Separate from now on: later Clawdmeter changes are not copied again.
    old.setValue("ui/theme", "Dracula")
    old.sync()
    assert app_settings.migrate_from_clawdmeter(old) == 0
    assert app_settings._settings().value("ui/theme") == "Nord"


def test_data_dir_copied_only_when_missing(tmp_path):
    old = tmp_path / "Clawdmeter"
    old.mkdir()
    (old / "usage_history.jsonl").write_text("x", encoding="utf-8")
    new = tmp_path / "AGENTMETER"
    assert app_settings.migrate_data_dir(str(old), str(new))
    assert (new / "usage_history.jsonl").read_text(encoding="utf-8") == "x"
    assert not app_settings.migrate_data_dir(str(old), str(new))   # already there
