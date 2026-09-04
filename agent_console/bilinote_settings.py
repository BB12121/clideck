from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from agent_console.bilinote_runtime import runtime_state_path

SUPPORTED_COOKIE_PLATFORMS = ("bilibili", "youtube", "douyin", "kuaishou")


class BiliNoteSettingsService:
    """Adapt BiliNote's configuration endpoints to a secret-safe CliDeck view."""

    def __init__(self, bridge: Any, *, repository_root: Path | str | None = None, state_path: Path | str | None = None) -> None:
        self.bridge = bridge
        self.repository_root = Path(repository_root or Path(__file__).resolve().parents[1]).expanduser().resolve()
        self.state_path = Path(state_path or runtime_state_path()).expanduser().resolve()

    def snapshot(self) -> dict[str, Any]:
        bridge_status = self._safe_call(getattr(self.bridge, "status", lambda: {}), {})
        backend_unavailable = isinstance(bridge_status, dict) and "backend_running" in bridge_status and not bridge_status.get("backend_running")
        if backend_unavailable:
            providers: list[dict[str, Any]] = []
            models: list[dict[str, Any]] = []
            cookies = {platform: {"platform": platform, "cookie_configured": False, "cookie_preview": ""} for platform in SUPPORTED_COOKIE_PLATFORMS}
            health: dict[str, Any] = {"ok": False, "reason": "BiliNote 后端尚未启动"}
        else:
            providers = self._safe_call(getattr(self.bridge, "list_providers", lambda: []), [])
            models = self._safe_call(getattr(self.bridge, "list_models", lambda: []), [])
            cookies = {
                platform: self._masked_cookie(self._safe_call(lambda p=platform: self.bridge.get_cookie(p), {}))
                for platform in SUPPORTED_COOKIE_PLATFORMS
            }
            health = self._safe_call(getattr(self.bridge, "system_health", lambda: {"ok": False}), {"ok": False, "reason": "BiliNote 后端尚未启动"})
        runtime = self._runtime_snapshot(bridge_status)
        return {
            "providers": [self._safe_provider(item) for item in providers if isinstance(item, dict)],
            "models": [item for item in models if isinstance(item, dict)],
            "cookies": cookies,
            "runtime": runtime,
            "health": health if isinstance(health, dict) else {"ok": True, "detail": health},
        }

    def update_runtime(self, payload: dict[str, Any]) -> dict[str, Any]:
        requested = str(payload.get("data_root") or "").strip()
        if not requested:
            return {"ok": False, "reason": "data_root_required"}
        data_root = Path(requested).expanduser().resolve()
        if _is_within(data_root, self.repository_root):
            return {"ok": False, "reason": "data_root_must_not_be_inside_repository"}
        data_root.mkdir(parents=True, exist_ok=True)
        saved = self._read_state()
        saved["data_root"] = str(data_root)
        self._write_state(saved)
        return {"ok": True, "data_root": str(data_root), "restart_required": True}

    def save_provider(self, payload: dict[str, Any]) -> dict[str, Any]:
        clean = _provider_payload(payload)
        result = self.bridge.save_provider(clean)
        return {"result": result, "providers": [self._safe_provider(item) for item in self._safe_call(self.bridge.list_providers, []) if isinstance(item, dict)]}

    def test_provider(self, payload: dict[str, Any]) -> dict[str, Any]:
        clean = {key: value for key, value in {"id": payload.get("id"), "api_key": payload.get("api_key"), "base_url": payload.get("base_url")}.items() if value is not None}
        return {"ok": bool(self.bridge.test_provider(clean))}

    def delete_provider(self, provider_id: str) -> dict[str, Any]:
        return {"result": self.bridge.delete_provider(provider_id)}

    def create_model(self, payload: dict[str, Any]) -> dict[str, Any]:
        provider_id = str(payload.get("provider_id") or "").strip()
        model_name = str(payload.get("model_name") or "").strip()
        if not provider_id or not model_name or len(model_name) > 200:
            raise ValueError("provider_id 和 model_name 必填。")
        return {"result": self.bridge.create_model({"provider_id": provider_id, "model_name": model_name})}

    def delete_model(self, model_id: int | str) -> dict[str, Any]:
        return {"result": self.bridge.delete_model(model_id)}

    def get_cookie(self, platform: str) -> dict[str, Any]:
        _validate_platform(platform)
        return self._masked_cookie(self.bridge.get_cookie(platform))

    def set_cookie(self, platform: str, cookie: str) -> dict[str, Any]:
        _validate_platform(platform)
        if len(cookie) > 100_000:
            raise ValueError("Cookie 内容过长。")
        self.bridge.set_cookie(platform, cookie)
        return {"platform": platform, "cookie_configured": bool(cookie.strip())}

    def _runtime_snapshot(self, bridge_status: dict[str, Any] | None = None) -> dict[str, Any]:
        bridge_status = bridge_status if isinstance(bridge_status, dict) else self._safe_call(getattr(self.bridge, "status", lambda: {}), {})
        state = self._read_state()
        data_root = str(state.get("data_root") or bridge_status.get("data_root") or "")
        return {
            "mode": bridge_status.get("runtime_mode", "bundled"),
            "code_root": bridge_status.get("code_root") or bridge_status.get("root", ""),
            "data_root": data_root,
            "note_output_dir": bridge_status.get("note_output_dir", ""),
            "backend_port": bridge_status.get("backend_port"),
            "restart_required": bool(state.get("data_root") and state.get("data_root") != bridge_status.get("data_root")),
        }

    def _read_state(self) -> dict[str, Any]:
        try:
            value = json.loads(self.state_path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError, json.JSONDecodeError):
            return {}

    def _write_state(self, value: dict[str, Any]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self.state_path)

    @staticmethod
    def _safe_call(callback, fallback):
        try:
            return callback()
        except Exception:
            return fallback

    @staticmethod
    def _safe_provider(item: dict[str, Any]) -> dict[str, Any]:
        result = {key: value for key, value in item.items() if key not in {"api_key", "secret", "token"}}
        key = str(item.get("api_key") or "")
        result["api_key_configured"] = bool(item.get("api_key_configured") or key)
        preview = str(item.get("api_key_preview") or key)
        result["api_key_preview"] = preview if "*" in preview else _mask_secret(preview)
        return result

    @staticmethod
    def _masked_cookie(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            return {"cookie_configured": False, "cookie_preview": ""}
        cookie = str(value.get("cookie") or "")
        return {
            "platform": str(value.get("platform") or ""),
            "cookie_configured": bool(cookie),
            "cookie_preview": _mask_secret(cookie),
        }


def _provider_payload(payload: dict[str, Any]) -> dict[str, Any]:
    allowed = {"id", "name", "api_key", "base_url", "logo", "type", "enabled"}
    result = {key: payload[key] for key in allowed if key in payload and payload[key] is not None}
    for key in ("id", "name", "base_url", "logo", "type"):
        if key in result:
            result[key] = str(result[key]).strip()
    if "api_key" in result:
        result["api_key"] = str(result["api_key"])
    # BiliNote's create endpoint requires a provider type.  CliDeck exposes
    # OpenAI-compatible providers, so custom is the safe default while still
    # allowing callers to pass an explicit type for compatibility.
    if not result.get("id"):
        result.setdefault("type", "custom")
        result.setdefault("logo", "custom")
    if not result.get("name") and not result.get("id"):
        raise ValueError("模型供应商名称必填。")
    return result


def _mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return value[:4] + "*" * min(20, len(value) - 8) + value[-4:]


def _validate_platform(platform: str) -> None:
    if str(platform or "").strip().lower() not in SUPPORTED_COOKIE_PLATFORMS:
        raise ValueError("不支持这个平台。")


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.relative_to(parent)
        return True
    except ValueError:
        return False
