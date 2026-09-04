from pathlib import Path

from agent_console.bilinote_settings import BiliNoteSettingsService


class FakeBridge:
    def __init__(self) -> None:
        self.providers = [{"id": "openai", "name": "OpenAI", "api_key": "sk-secret", "base_url": "x"}]

    def list_providers(self):
        return self.providers

    def list_models(self):
        return [{"id": 1, "provider_id": "openai", "model_name": "gpt-5"}]

    def get_cookie(self, platform):
        return {"platform": platform, "cookie": "cookie-secret"}

    def system_health(self):
        return {"ok": True}

    def status(self):
        return {"runtime_mode": "bundled", "code_root": "/repo/vendor", "data_root": "/data", "note_output_dir": "/data/note_results", "backend_port": 8483}


def test_settings_snapshot_masks_api_keys_and_cookies(tmp_path: Path) -> None:
    snapshot = BiliNoteSettingsService(FakeBridge(), state_path=tmp_path / "state.json").snapshot()
    assert snapshot["providers"][0]["api_key_configured"] is True
    assert "sk-secret" not in repr(snapshot)
    assert "cookie-secret" not in repr(snapshot)
    assert snapshot["cookies"]["bilibili"]["cookie_configured"] is True


def test_update_runtime_rejects_repository_path(tmp_path: Path) -> None:
    service = BiliNoteSettingsService(FakeBridge(), repository_root=tmp_path / "repo", state_path=tmp_path / "state.json")
    result = service.update_runtime({"data_root": str(tmp_path / "repo" / "outputs")})
    assert result["ok"] is False
    assert result["reason"] == "data_root_must_not_be_inside_repository"


def test_update_runtime_persists_external_data_path_and_requires_restart(tmp_path: Path) -> None:
    service = BiliNoteSettingsService(FakeBridge(), repository_root=tmp_path / "repo", state_path=tmp_path / "state.json")
    result = service.update_runtime({"data_root": str(tmp_path / "user-data")})
    assert result == {"ok": True, "data_root": str((tmp_path / "user-data").resolve()), "restart_required": True}
    assert (tmp_path / "state.json").is_file()


def test_new_provider_payload_gets_bilinote_required_compatibility_fields() -> None:
    service = BiliNoteSettingsService(FakeBridge(), state_path=Path("provider-state.json"))
    captured: dict = {}

    def save_provider(payload):
        captured.update(payload)
        return True

    service.bridge.save_provider = save_provider
    service.bridge.list_providers = lambda: []
    service.save_provider({"name": "兼容 GPT", "api_key": "sk-test", "base_url": "https://example.test/v1"})

    assert captured["type"] == "custom"
    assert captured["logo"] == "custom"


def test_snapshot_skips_slow_backend_calls_when_engine_is_stopped(tmp_path: Path) -> None:
    class StoppedBridge(FakeBridge):
        def status(self):
            return {"backend_running": False, "runtime_mode": "bundled", "data_root": str(tmp_path)}

        def list_providers(self):
            raise AssertionError("provider endpoint should not be queried")

    snapshot = BiliNoteSettingsService(StoppedBridge(), state_path=tmp_path / "state.json").snapshot()

    assert snapshot["providers"] == []
    assert snapshot["health"]["ok"] is False


def test_snapshot_masks_untrusted_provider_previews(tmp_path: Path) -> None:
    bridge = FakeBridge()
    bridge.providers = [{"id": "openai", "name": "OpenAI", "api_key_preview": "sk-secret-preview"}]

    snapshot = BiliNoteSettingsService(bridge, state_path=tmp_path / "state.json").snapshot()

    assert snapshot["providers"][0]["api_key_preview"] != "sk-secret-preview"
    assert "sk-secret-preview" not in repr(snapshot)
