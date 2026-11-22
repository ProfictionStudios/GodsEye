"""The AI core's settings really reach settings.json (22 Nov 2026: save_settings dropped the unknown 'core' key, so role pins, model
switches, providers, skills and remote access were never kept; other tests replace the settings store and missed it)."""
import json


def test_core_settings_are_saved_to_the_file(tmp_path, monkeypatch):
    from app import config as C
    from app.core import providers as P
    monkeypatch.setattr(C, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(C, "CONFIG_DIR", tmp_path)
    P.save_core({"remote": {"enabled": True}, "roles": {"coding": "ollama/qwen3.6:27b"}})
    on_disk = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert on_disk["core"]["remote"] == {"enabled": True} and on_disk["core"]["roles"]["coding"] == "ollama/qwen3.6:27b"
    assert P.core_settings()["remote"]["enabled"] is True
