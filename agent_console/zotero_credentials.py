from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
from pathlib import Path
from typing import Any, Mapping, Protocol


class SecretProtector(Protocol):
    name: str

    def protect(self, value: str) -> str: ...

    def unprotect(self, value: str) -> str: ...


class ZoteroCredentialStore(Protocol):
    protection: str

    def load(self) -> dict[str, str]: ...

    def save(self, value: Mapping[str, str]) -> None: ...

    def clear(self) -> None: ...


class LocalZoteroCredentialStore:
    """Persist Zotero credentials without exposing the secret to callers.

    Windows uses DPAPI scoped to the current OS user. Other platforms retain
    the same interface with a permission-restricted local file adapter.
    """

    def __init__(self, path: Path | str | None = None, protector: SecretProtector | None = None) -> None:
        self.path = Path(path).expanduser().resolve() if path else self._default_path()
        self.protector = protector or self._default_protector()
        self.protection = self.protector.name

    @classmethod
    def from_environment(cls) -> "LocalZoteroCredentialStore":
        configured = str(os.environ.get("CLIDECK_ZOTERO_CREDENTIALS_PATH") or "").strip()
        return cls(configured or None)

    def load(self) -> dict[str, str]:
        if not self.path.is_file():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return {}
            encrypted = str(payload.get("api_key_protected") or "")
            api_key = self.protector.unprotect(encrypted) if encrypted else ""
            return {
                "library_type": str(payload.get("library_type") or "user"),
                "library_id": str(payload.get("library_id") or ""),
                "api_key": api_key,
            }
        except (OSError, ValueError, json.JSONDecodeError):
            return {}

    def save(self, value: Mapping[str, str]) -> None:
        library_type = str(value.get("library_type") or "user")
        library_id = str(value.get("library_id") or "").strip()
        api_key = str(value.get("api_key") or "").strip()
        if not library_id or not api_key:
            raise ValueError("Zotero User ID 和 API Key 不能为空。")
        payload = {
            "version": 1,
            "library_type": library_type,
            "library_id": library_id,
            "api_key_protected": self.protector.protect(api_key),
            "protection": self.protection,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, self.path)

    def clear(self) -> None:
        try:
            self.path.unlink(missing_ok=True)
        except TypeError:
            if self.path.exists():
                self.path.unlink()

    @staticmethod
    def _default_path() -> Path:
        if sys.platform == "win32":
            root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            return (root / "CliDeck" / "zotero-web.json").resolve()
        root = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
        return (root / "clideck" / "zotero-web.json").resolve()

    @staticmethod
    def _default_protector() -> SecretProtector:
        if sys.platform == "win32":
            return WindowsDpapiProtector()
        return RestrictedFileProtector()


class RestrictedFileProtector:
    """Portable fallback; secrecy relies on the credential file's mode."""

    name = "restricted_file"

    def protect(self, value: str) -> str:
        return base64.b64encode(value.encode("utf-8")).decode("ascii")

    def unprotect(self, value: str) -> str:
        return base64.b64decode(value.encode("ascii"), validate=True).decode("utf-8")


class WindowsDpapiProtector:
    """Encrypt secrets for the current Windows user through CryptProtectData."""

    name = "windows_dpapi"
    _ui_forbidden = 0x1

    class _DataBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", ctypes.c_ulong),
            ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    def protect(self, value: str) -> str:
        protected = self._crypt(value.encode("utf-8"), decrypt=False)
        return base64.b64encode(protected).decode("ascii")

    def unprotect(self, value: str) -> str:
        encrypted = base64.b64decode(value.encode("ascii"), validate=True)
        return self._crypt(encrypted, decrypt=True).decode("utf-8")

    def _crypt(self, value: bytes, *, decrypt: bool) -> bytes:
        if sys.platform != "win32":
            raise OSError("Windows DPAPI is unavailable on this platform.")
        buffer = ctypes.create_string_buffer(value)
        source = self._DataBlob(
            len(value),
            ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)),
        )
        target = self._DataBlob()
        crypt32 = ctypes.windll.crypt32
        if decrypt:
            succeeded = crypt32.CryptUnprotectData(
                ctypes.byref(source),
                None,
                None,
                None,
                None,
                self._ui_forbidden,
                ctypes.byref(target),
            )
        else:
            succeeded = crypt32.CryptProtectData(
                ctypes.byref(source),
                "CliDeck Zotero API Key",
                None,
                None,
                None,
                self._ui_forbidden,
                ctypes.byref(target),
            )
        if not succeeded:
            raise ctypes.WinError()
        try:
            return ctypes.string_at(target.pbData, target.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(target.pbData)
