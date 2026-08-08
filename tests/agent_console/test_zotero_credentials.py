import json
from pathlib import Path

from agent_console.zotero_credentials import LocalZoteroCredentialStore


def test_local_credential_store_never_writes_plaintext_secret(tmp_path: Path):
    path = tmp_path / "zotero-web.json"
    store = LocalZoteroCredentialStore(path, PrefixProtector())

    store.save(
        {
            "library_type": "user",
            "library_id": "20039969",
            "api_key": "private-zotero-key",
        }
    )

    raw = path.read_text(encoding="utf-8")
    payload = json.loads(raw)
    assert "private-zotero-key" not in raw
    assert payload["protection"] == "test_protector"
    assert store.load() == {
        "library_type": "user",
        "library_id": "20039969",
        "api_key": "private-zotero-key",
    }

    store.clear()
    assert path.exists() is False
    assert store.load() == {}


class PrefixProtector:
    name = "test_protector"

    @staticmethod
    def protect(value: str) -> str:
        return "sealed:" + value[::-1]

    @staticmethod
    def unprotect(value: str) -> str:
        assert value.startswith("sealed:")
        return value.removeprefix("sealed:")[::-1]
