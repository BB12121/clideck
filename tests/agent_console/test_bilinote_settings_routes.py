from unittest.mock import Mock

from fastapi.testclient import TestClient

from agent_console.server import create_app


def test_bilinote_settings_routes_use_secret_safe_adapter() -> None:
    app = create_app()
    settings = Mock()
    settings.snapshot.return_value = {
        "providers": [{"id": "openai", "name": "OpenAI", "api_key_configured": True, "api_key_preview": "sk-****"}],
        "models": [],
        "cookies": {},
        "runtime": {"mode": "bundled", "data_root": "/data", "restart_required": False},
        "health": {"ok": True},
    }
    settings.update_runtime.return_value = {"ok": True, "data_root": "/data-new", "restart_required": True}
    settings.save_provider.return_value = {"result": True, "providers": []}
    app.state.bilinote_settings = settings
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 42000))

    assert client.get("/api/video-learning/settings").json()["settings"]["providers"][0]["api_key_preview"] == "sk-****"
    assert client.put("/api/video-learning/settings/runtime", json={"data_root": "/data-new"}).json()["runtime"]["restart_required"] is True
    assert client.post("/api/video-learning/settings/providers", json={"name": "OpenAI", "api_key": "sk-secret"}).status_code == 200
    settings.save_provider.assert_called_once_with({"name": "OpenAI", "api_key": "sk-secret"})
