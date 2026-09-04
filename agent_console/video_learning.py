from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import shutil
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from agent_console.bilinote import BiliNoteBridge


_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_TIME_RE = re.compile(r"(?:Content-)?\[(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.\d+)?\]")
_STUDY_DIR_NAME = ".clideck-study"


class VideoLearningError(RuntimeError):
    """A user-facing error raised by the video learning module."""


class VideoLearningService:
    """Expose BiliNote output as stable video-learning sessions.

    CliDeck owns the learning interaction and revision history while BiliNote
    remains responsible for ingestion, transcription, and model credentials.
    """

    def __init__(self, bridge: BiliNoteBridge) -> None:
        self.bridge = bridge
        self._lock = threading.RLock()

    def library(self) -> dict[str, Any]:
        sessions: list[dict[str, Any]] = []
        note_dir = self.bridge.note_output_dir()
        if note_dir.is_dir():
            for path in note_dir.glob("*.json"):
                if _is_sidecar(path.name):
                    continue
                try:
                    payload = _read_json(path)
                except (OSError, ValueError, json.JSONDecodeError):
                    continue
                if not _is_note_payload(payload):
                    continue
                with self._lock:
                    state = self._load_state_synced(path.stem, payload, path)
                sessions.append(self._session_summary(path.stem, payload, path, version_count=len(state["versions"])))
        sessions.sort(key=lambda item: float(item.get("updated_at") or 0), reverse=True)
        return {
            "sessions": sessions,
            "count": len(sessions),
            "module": self.bridge.status(),
        }

    def session(self, session_id: str, version_id: str = "") -> dict[str, Any]:
        payload, path = self._load_note(session_id)
        with self._lock:
            state = self._load_state_synced(session_id, payload, path)
        version = _select_version(state, version_id)
        markdown = str(version.get("markdown") or "")
        segments = _transcript_segments(payload.get("transcript"))
        chapters = _parse_chapters(markdown)
        messages = [item for item in state.get("messages", []) if item.get("version_id") == version["id"]]
        revisions = [item for item in state.get("revisions", []) if item.get("version_id") == version["id"]]
        summary = self._session_summary(session_id, payload, path, version_count=len(state["versions"]))
        summary.update(
            {
                "markdown": markdown,
                "chapters": chapters,
                "transcript": _merge_transcript_segments(segments),
                "messages": messages,
                "revisions": revisions,
                "model_options": self._model_options(),
                "selected_version_id": version["id"],
                "versions": _version_summaries(state),
            }
        )
        return summary

    def context(
        self,
        session_id: str,
        at_seconds: float,
        *,
        radius: float = 75,
        version_id: str = "",
    ) -> dict[str, Any]:
        payload, path = self._load_note(session_id)
        with self._lock:
            state = self._load_state_synced(session_id, payload, path)
        version = _select_version(state, version_id)
        markdown = str(version.get("markdown") or "")
        return _learning_context(payload, markdown, at_seconds, radius=radius)

    def _context_for_version(
        self,
        payload: dict[str, Any],
        markdown: str,
        at_seconds: float,
        *,
        radius: float = 75,
    ) -> dict[str, Any]:
        return _learning_context(payload, markdown, at_seconds, radius=radius)

    def _session_for_state(
        self,
        session_id: str,
        payload: dict[str, Any],
        path: Path,
        state: dict[str, Any],
        version_id: str,
    ) -> dict[str, Any]:
        version = _select_version(state, version_id)
        markdown = str(version.get("markdown") or "")
        chapters = _parse_chapters(markdown)
        segments = _transcript_segments(payload.get("transcript"))
        summary = self._session_summary(session_id, payload, path, version_count=len(state["versions"]))
        summary.update(
            {
                "markdown": markdown,
                "chapters": chapters,
                "transcript": _merge_transcript_segments(segments),
                "messages": [item for item in state.get("messages", []) if item.get("version_id") == version["id"]],
                "revisions": [item for item in state.get("revisions", []) if item.get("version_id") == version["id"]],
                "model_options": self._model_options(),
                "selected_version_id": version["id"],
                "versions": _version_summaries(state),
            }
        )
        return summary

    def ask(
        self,
        session_id: str,
        *,
        at_seconds: float,
        question: str,
        include_frame: bool = True,
        provider_id: str = "",
        model_name: str = "",
        version_id: str = "",
    ) -> dict[str, Any]:
        clean_question = str(question or "").strip()
        if not clean_question:
            raise VideoLearningError("请先输入想问的问题。")
        if len(clean_question) > 4000:
            raise VideoLearningError("问题过长，请控制在 4000 字以内。")

        with self._lock:
            payload, path = self._load_note(session_id)
            state = self._load_state_synced(session_id, payload, path)
            version = _select_version(state, version_id)
            markdown = str(version.get("markdown") or "")
            chapters = _parse_chapters(markdown)
            context = self._context_for_version(payload, markdown, at_seconds)
            current_chapter = context.get("chapter") or (chapters[0] if chapters else None)
            note_context = _related_note_context(chapters, current_chapter, clean_question)
            note_version = hashlib.sha1(markdown.encode("utf-8")).hexdigest()[:12]
            frame, frame_data_url = self._capture_frame(session_id, payload, markdown, at_seconds) if include_frame else (None, "")
            recent_messages = [
                item for item in state.get("messages", []) if item.get("version_id") == version["id"]
            ][-8:]
            response = self.bridge.study_chat(
                {
                    "task_id": session_id,
                    "at_seconds": max(0, float(at_seconds)),
                    "question": clean_question,
                    "provider_id": str(provider_id or ""),
                    "model_name": str(model_name or ""),
                    "transcript_context": context.get("transcript", []),
                    "current_chapter": current_chapter,
                    "chapter_outline": [
                        {"id": chapter["id"], "title": chapter["title"], "start_seconds": chapter["start_seconds"]}
                        for chapter in chapters
                    ],
                    "note_context": note_context,
                    "note_version": note_version,
                    "version_id": version["id"],
                    "conversation": [
                        {"role": item.get("role"), "content": item.get("content")}
                        for item in recent_messages
                        if item.get("role") in {"user", "assistant"}
                    ],
                    "frame_data_url": frame_data_url,
                }
            )
            answer = str(response.get("answer") or "").strip()
            if not answer:
                raise VideoLearningError("模型没有返回有效回答，请重试或更换模型。")

            now = int(time.time() * 1000)
            user_message = {
                "id": f"message-{uuid4().hex}",
                "role": "user",
                "content": clean_question,
                "at_seconds": max(0, float(at_seconds)),
                "created_at": now,
                "version_id": version["id"],
                "context": {
                    "frame": frame,
                    "transcript": context.get("transcript", []),
                    "start_seconds": min((float(item.get("start") or 0) for item in context.get("transcript", [])), default=max(0, float(at_seconds))),
                    "end_seconds": max((float(item.get("end") or 0) for item in context.get("transcript", [])), default=max(0, float(at_seconds))),
                    "chapter_id": str((current_chapter or {}).get("id") or ""),
                    "chapter_title": str((current_chapter or {}).get("title") or ""),
                    "notes": [
                        {
                            "id": str(item.get("id") or ""),
                            "title": str(item.get("title") or ""),
                            "start_seconds": float(item.get("start_seconds") or 0),
                        }
                        for item in note_context
                    ],
                    "note_version": note_version,
                    "version_id": version["id"],
                },
            }
            assistant_message = {
                "id": f"message-{uuid4().hex}",
                "role": "assistant",
                "content": answer,
                "understanding": str(response.get("understanding") or "").strip(),
                "at_seconds": max(0, float(at_seconds)),
                "created_at": now + 1,
                "version_id": version["id"],
            }

            revision = _validated_revision(
                response.get("note_revision"),
                chapters,
                current_chapter,
                source_message_id=assistant_message["id"],
                at_seconds=max(0, float(at_seconds)),
                version_id=version["id"],
            )
            if revision:
                assistant_message["revision_id"] = revision["id"]
                state.setdefault("revisions", []).append(revision)
            state.setdefault("messages", []).extend([user_message, assistant_message])
            state["updated_at"] = now
            self._save_state(session_id, state)
            return {
                "user_message": user_message,
                "assistant_message": assistant_message,
                "revision": revision,
            }

    def apply_revision(self, session_id: str, revision_id: str) -> dict[str, Any]:
        with self._lock:
            payload, note_path = self._load_note(session_id)
            state = self._load_state_synced(session_id, payload, note_path)
            revision = _find_revision(state, revision_id)
            version = _select_version(state, str(revision.get("version_id") or ""))
            if revision.get("status") == "applied":
                return {
                    "revision": revision,
                    "session": self._session_for_state(session_id, payload, note_path, state, version["id"]),
                }
            if revision.get("status") == "dismissed":
                raise VideoLearningError("这条笔记建议已忽略，不能再写入。")

            markdown = str(version.get("markdown") or "")
            marker = f"<!-- clideck:revision:{revision_id} -->"
            if marker not in markdown:
                updated = _apply_markdown_revision(markdown, revision, marker)
                self._backup_markdown(session_id, version["id"], markdown)
                version["markdown"] = updated
                version["updated_at"] = int(time.time() * 1000)
                version["edited"] = True
                if _write_source_version(payload, version, updated):
                    version.setdefault("source_hashes", []).append(_markdown_hash(updated))
                    version["source_hashes"] = list(dict.fromkeys(version["source_hashes"]))
                    _atomic_write_json(note_path, payload)
                    markdown_path = note_path.with_name(f"{session_id}_markdown.md")
                    _atomic_write_text(markdown_path, updated)

            revision["status"] = "applied"
            revision["applied_at"] = int(time.time() * 1000)
            state["updated_at"] = revision["applied_at"]
            self._save_state(session_id, state)
            return {
                "revision": revision,
                "session": self._session_for_state(session_id, payload, note_path, state, version["id"]),
            }

    def dismiss_revision(self, session_id: str, revision_id: str) -> dict[str, Any]:
        with self._lock:
            payload, note_path = self._load_note(session_id)
            state = self._load_state_synced(session_id, payload, note_path)
            revision = _find_revision(state, revision_id)
            if revision.get("status") != "applied":
                revision["status"] = "dismissed"
                revision["dismissed_at"] = int(time.time() * 1000)
                state["updated_at"] = revision["dismissed_at"]
                self._save_state(session_id, state)
            return {"revision": revision}

    def media_path(self, session_id: str) -> tuple[Path, str]:
        payload, _ = self._load_note(session_id)
        audio_meta = payload.get("audio_meta") if isinstance(payload.get("audio_meta"), dict) else {}
        candidates = [audio_meta.get("video_path"), audio_meta.get("file_path")]
        for raw_path in candidates:
            if not raw_path:
                continue
            path = Path(str(raw_path)).expanduser().resolve()
            if path.is_file():
                kind = "video" if path.suffix.lower() in {".mp4", ".webm", ".mov", ".mkv"} else "audio"
                return path, kind
        raise VideoLearningError("这份笔记没有可播放的本地媒体文件。")

    def frame_path(self, session_id: str, frame_id: str) -> Path:
        self._load_note(session_id)
        if not re.fullmatch(r"frame-\d{1,16}\.jpg", str(frame_id or "")):
            raise VideoLearningError("无效的时间点画面 ID。")
        frame_dir = (self.bridge.note_output_dir() / _STUDY_DIR_NAME / "frames" / session_id).resolve()
        path = (frame_dir / frame_id).resolve()
        if path.parent != frame_dir or not path.is_file():
            raise VideoLearningError("没有找到这个时间点画面。")
        return path

    def _session_summary(
        self,
        session_id: str,
        payload: dict[str, Any],
        path: Path,
        *,
        version_count: int = 1,
    ) -> dict[str, Any]:
        audio_meta = payload.get("audio_meta") if isinstance(payload.get("audio_meta"), dict) else {}
        raw_info = audio_meta.get("raw_info") if isinstance(audio_meta.get("raw_info"), dict) else {}
        source_url = str(raw_info.get("webpage_url") or raw_info.get("original_url") or "")
        video_id = str(audio_meta.get("video_id") or raw_info.get("id") or "")
        platform = str(audio_meta.get("platform") or "local")
        cover_url = str(audio_meta.get("cover_url") or raw_info.get("thumbnail") or "")
        if cover_url.startswith("http://"):
            cover_url = "https://" + cover_url.removeprefix("http://")
        local_kind = ""
        local_available = False
        for candidate in (audio_meta.get("video_path"), audio_meta.get("file_path")):
            if candidate and Path(str(candidate)).expanduser().is_file():
                local_available = True
                local_kind = "video" if Path(str(candidate)).suffix.lower() in {".mp4", ".webm", ".mov", ".mkv"} else "audio"
                if local_kind == "video":
                    break
        return {
            "id": session_id,
            "title": str(audio_meta.get("title") or raw_info.get("title") or session_id),
            "duration": float(audio_meta.get("duration") or raw_info.get("duration") or 0),
            "platform": platform,
            "video_id": video_id,
            "source_url": source_url,
            "cover_url": cover_url,
            "updated_at": path.stat().st_mtime,
            "local_media_available": local_available,
            "local_media_kind": local_kind,
            "embed_url": _embed_url(platform, video_id),
            "description": str(raw_info.get("description") or ""),
            "transcript_language": str((payload.get("transcript") or {}).get("language") or "")
            if isinstance(payload.get("transcript"), dict)
            else "",
            "version_count": max(1, int(version_count or 1)),
        }

    def _load_note(self, session_id: str) -> tuple[dict[str, Any], Path]:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", str(session_id or "")):
            raise VideoLearningError("无效的视频学习会话 ID。")
        note_dir = self.bridge.note_output_dir()
        path = (note_dir / f"{session_id}.json").resolve()
        if path.parent != note_dir.resolve() or not path.is_file():
            raise VideoLearningError("没有找到这份视频笔记。")
        try:
            payload = _read_json(path)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise VideoLearningError("视频笔记文件损坏或暂时无法读取。") from exc
        if not _is_note_payload(payload):
            raise VideoLearningError("这不是一份有效的 BiliNote 笔记。")
        return payload, path

    def _state_path(self, session_id: str) -> Path:
        return self.bridge.note_output_dir() / _STUDY_DIR_NAME / f"{session_id}.json"

    def _load_state(self, session_id: str) -> dict[str, Any]:
        path = self._state_path(session_id)
        if not path.is_file():
            return {"schema": 2, "session_id": session_id, "versions": [], "messages": [], "revisions": []}
        try:
            payload = _read_json(path)
        except (OSError, ValueError, json.JSONDecodeError):
            return {"schema": 2, "session_id": session_id, "versions": [], "messages": [], "revisions": []}
        if not isinstance(payload, dict):
            return {"schema": 2, "session_id": session_id, "versions": [], "messages": [], "revisions": []}
        payload.setdefault("versions", [])
        payload.setdefault("messages", [])
        payload.setdefault("revisions", [])
        return payload

    def _load_state_synced(
        self,
        session_id: str,
        payload: dict[str, Any],
        note_path: Path,
    ) -> dict[str, Any]:
        state = self._load_state(session_id)
        if _sync_note_versions(state, payload, note_path):
            self._save_state(session_id, state)
        return state

    def _save_state(self, session_id: str, state: dict[str, Any]) -> None:
        _atomic_write_json(self._state_path(session_id), state)

    def _backup_markdown(self, session_id: str, version_id: str, markdown: str) -> None:
        timestamp = time.strftime("%Y%m%d-%H%M%S")
        safe_version = re.sub(r"[^A-Za-z0-9._-]+", "-", version_id).strip("-")[:48] or "version"
        path = self.bridge.note_output_dir() / _STUDY_DIR_NAME / "backups" / f"{session_id}.{safe_version}.{timestamp}.md"
        if path.exists():
            path = path.with_name(f"{path.stem}-{uuid4().hex[:6]}.md")
        _atomic_write_text(path, markdown)

    def _capture_frame(
        self,
        session_id: str,
        payload: dict[str, Any],
        markdown: str,
        at_seconds: float,
    ) -> tuple[dict[str, Any] | None, str]:
        frame_dir = self.bridge.note_output_dir() / _STUDY_DIR_NAME / "frames" / session_id
        frame_id = f"frame-{int(max(0, float(at_seconds)) * 1000):012d}.jpg"
        target = frame_dir / frame_id
        source = "exact_frame"
        data_url = ""
        if target.is_file():
            data_url = _image_data_url(target)
        else:
            audio_meta = payload.get("audio_meta") if isinstance(payload.get("audio_meta"), dict) else {}
            raw_info = audio_meta.get("raw_info") if isinstance(audio_meta.get("raw_info"), dict) else {}
            local_video = str(audio_meta.get("video_path") or "")
            source_url = str(raw_info.get("webpage_url") or raw_info.get("original_url") or "")
            try:
                result = self.bridge.study_frame(
                    {
                        "task_id": session_id,
                        "at_seconds": max(0, float(at_seconds)),
                        "platform": str(audio_meta.get("platform") or ""),
                        "source_url": source_url,
                        "local_video_path": local_video,
                    }
                )
                data_url = str(result.get("data_url") or "")
                if not data_url.startswith("data:image/"):
                    raise RuntimeError("截帧结果不包含图片。")
                _write_data_url(target, data_url)
                source = str(result.get("source") or "exact_frame")
            except (RuntimeError, AttributeError):
                bridge_root = getattr(self.bridge, "root", None)
                fallback = _nearest_markdown_screenshot(Path(bridge_root), markdown, at_seconds) if bridge_root else None
                if fallback is None:
                    return None, ""
                fallback_path, fallback_seconds = fallback
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(fallback_path, target)
                data_url = _image_data_url(target)
                source = "nearby_note_screenshot"
                at_seconds = fallback_seconds
        return (
            {
                "id": frame_id,
                "url": f"/api/video-learning/sessions/{session_id}/frames/{frame_id}",
                "at_seconds": max(0, float(at_seconds)),
                "source": source,
            },
            data_url,
        )

    def _model_options(self) -> list[dict[str, str]]:
        try:
            options = self.bridge.study_options()
            return sorted(
                options,
                key=lambda item: (
                    0 if "openai" in str(item.get("provider_name") or "").lower()
                    or str(item.get("model_name") or "").lower().startswith("gpt") else 1,
                    str(item.get("provider_name") or "").lower(),
                    str(item.get("model_name") or "").lower(),
                ),
            )
        except RuntimeError:
            return []


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("expected a JSON object")
    return payload


def _markdown_hash(markdown: str) -> str:
    return hashlib.sha1(markdown.encode("utf-8")).hexdigest()


def _source_note_versions(payload: dict[str, Any], note_path: Path) -> list[dict[str, Any]]:
    raw_markdown = payload.get("markdown")
    form_data = payload.get("form_data") if isinstance(payload.get("form_data"), dict) else {}
    fallback_created_at = str(
        payload.get("created_at")
        or datetime.fromtimestamp(note_path.stat().st_mtime).astimezone().isoformat()
    )
    entries: list[tuple[str, dict[str, Any], str]] = []
    if isinstance(raw_markdown, str):
        entries.append((raw_markdown, {}, "single"))
    elif isinstance(raw_markdown, list):
        for item in raw_markdown:
            if isinstance(item, dict) and isinstance(item.get("content"), str):
                entries.append((str(item.get("content") or ""), item, "array"))

    versions: list[dict[str, Any]] = []
    for markdown, metadata, source_kind in entries:
        if not markdown.strip():
            continue
        content_hash = _markdown_hash(markdown)
        raw_source_id = str(metadata.get("ver_id") or "").strip()
        source_id = raw_source_id[:160]
        versions.append(
            {
                "source_version_id": source_id,
                "source_kind": source_kind,
                "source_hash": content_hash,
                "markdown": markdown,
                "created_at": str(metadata.get("created_at") or fallback_created_at),
                "model_name": str(metadata.get("model_name") or form_data.get("model_name") or payload.get("model_name") or ""),
                "style": str(metadata.get("style") or form_data.get("style") or payload.get("style") or ""),
            }
        )
    return versions


def _sync_note_versions(state: dict[str, Any], payload: dict[str, Any], note_path: Path) -> bool:
    changed = False
    if state.get("schema") != 2:
        state["schema"] = 2
        changed = True
    versions = state.get("versions")
    if not isinstance(versions, list):
        versions = []
        state["versions"] = versions
        changed = True
    versions[:] = [item for item in versions if isinstance(item, dict) and isinstance(item.get("markdown"), str)]

    source_versions = _source_note_versions(payload, note_path)
    synced_source_versions: list[dict[str, Any]] = []
    for source in source_versions:
        source_hash = source["source_hash"]
        existing = next(
            (
                item
                for item in versions
                if source_hash in item.get("source_hashes", [])
                or _markdown_hash(str(item.get("markdown") or "")) == source_hash
            ),
            None,
        )
        if existing is not None:
            hashes = list(dict.fromkeys([*existing.get("source_hashes", []), source_hash]))
            if existing.get("source_hashes") != hashes:
                existing["source_hashes"] = hashes
                changed = True
            for key in ("source_version_id", "source_kind", "model_name", "style"):
                if not existing.get(key) and source.get(key):
                    existing[key] = source[key]
                    changed = True
            synced_source_versions.append(existing)
            continue

        base_id = source["source_version_id"] or f"version-{source_hash[:12]}"
        version_id = base_id
        used_ids = {str(item.get("id") or "") for item in versions}
        if version_id in used_ids:
            version_id = f"{base_id[:145]}-{source_hash[:8]}"
        if version_id in used_ids:
            version_id = f"version-{uuid4().hex}"
        now = int(time.time() * 1000)
        imported_version = {
            "id": version_id,
            "markdown": source["markdown"],
            "created_at": source["created_at"],
            "updated_at": now,
            "imported_at": now,
            "model_name": source["model_name"],
            "style": source["style"],
            "source": "bilinote",
            "source_kind": source["source_kind"],
            "source_version_id": source["source_version_id"],
            "source_hashes": [source_hash],
            "edited": False,
        }
        versions.append(imported_version)
        synced_source_versions.append(imported_version)
        changed = True

    if not versions:
        raise VideoLearningError("这份视频笔记没有可读取的 Markdown 内容。")
    if synced_source_versions:
        current_source_version = (
            synced_source_versions[0]
            if len(source_versions) == 1
            else _sorted_versions(synced_source_versions)[0]
        )
        current_source_version_id = str(current_source_version.get("id") or "")
        if state.get("current_source_version_id") != current_source_version_id:
            state["current_source_version_id"] = current_source_version_id
            changed = True
    default_version_id = _sorted_versions(versions)[0]["id"]
    for collection_name in ("messages", "revisions"):
        collection = state.get(collection_name)
        if not isinstance(collection, list):
            state[collection_name] = []
            changed = True
            continue
        for item in collection:
            if isinstance(item, dict) and not item.get("version_id"):
                item["version_id"] = default_version_id
                changed = True
    return changed


def _created_timestamp(version: dict[str, Any]) -> float:
    raw = version.get("created_at")
    if isinstance(raw, (int, float)):
        value = float(raw)
        return value / 1000 if value > 10_000_000_000 else value
    if raw:
        try:
            return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    fallback = float(version.get("updated_at") or version.get("imported_at") or 0)
    return fallback / 1000 if fallback > 10_000_000_000 else fallback


def _sorted_versions(versions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(versions, key=lambda item: (_created_timestamp(item), float(item.get("imported_at") or 0)), reverse=True)


def _select_version(state: dict[str, Any], version_id: str = "") -> dict[str, Any]:
    versions = [item for item in state.get("versions", []) if isinstance(item, dict)]
    if version_id:
        selected = next((item for item in versions if item.get("id") == version_id), None)
        if selected is None:
            raise VideoLearningError("没有找到这个笔记版本，它可能已经被清理。")
        return selected
    if not versions:
        raise VideoLearningError("这份视频笔记还没有可用版本。")
    current_source_version_id = str(state.get("current_source_version_id") or "")
    if current_source_version_id:
        current_source_version = next(
            (item for item in versions if item.get("id") == current_source_version_id),
            None,
        )
        if current_source_version is not None:
            return current_source_version
    return _sorted_versions(versions)[0]


def _version_summaries(state: dict[str, Any]) -> list[dict[str, Any]]:
    versions = _sorted_versions([item for item in state.get("versions", []) if isinstance(item, dict)])
    revisions = [item for item in state.get("revisions", []) if isinstance(item, dict)]
    count = len(versions)
    return [
        {
            "id": version["id"],
            "label": f"版本 {count - index}",
            "created_at": str(version.get("created_at") or ""),
            "updated_at": int(version.get("updated_at") or 0),
            "model_name": str(version.get("model_name") or ""),
            "style": str(version.get("style") or ""),
            "source": str(version.get("source") or "bilinote"),
            "edited": bool(version.get("edited")),
            "revision_count": sum(1 for item in revisions if item.get("version_id") == version.get("id") and item.get("status") == "applied"),
        }
        for index, version in enumerate(versions)
    ]


def _write_source_version(payload: dict[str, Any], version: dict[str, Any], markdown: str) -> bool:
    observed_hashes = set(str(item) for item in version.get("source_hashes", []))
    raw_markdown = payload.get("markdown")
    if isinstance(raw_markdown, str):
        if _markdown_hash(raw_markdown) not in observed_hashes:
            return False
        payload["markdown"] = markdown
        return True
    if not isinstance(raw_markdown, list):
        return False
    source_version_id = str(version.get("source_version_id") or "")
    for item in raw_markdown:
        if not isinstance(item, dict) or not isinstance(item.get("content"), str):
            continue
        same_id = source_version_id and str(item.get("ver_id") or "") == source_version_id
        same_hash = _markdown_hash(str(item.get("content") or "")) in observed_hashes
        if (same_id and same_hash) or (not source_version_id and same_hash):
            item["content"] = markdown
            return True
    return False


def _learning_context(
    payload: dict[str, Any],
    markdown: str,
    at_seconds: float,
    *,
    radius: float = 75,
) -> dict[str, Any]:
    chapters = _parse_chapters(markdown)
    segments = _transcript_segments(payload.get("transcript"))
    current = _chapter_at(chapters, at_seconds)
    nearby = [
        segment
        for segment in segments
        if float(segment["end"]) >= at_seconds - radius and float(segment["start"]) <= at_seconds + radius
    ]
    if not nearby and segments:
        nearby = sorted(segments, key=lambda segment: abs(float(segment["start"]) - at_seconds))[:12]
        nearby.sort(key=lambda segment: float(segment["start"]))
    return {
        "at_seconds": max(0, float(at_seconds)),
        "chapter": current,
        "transcript": _merge_transcript_segments(nearby, target_seconds=8, target_chars=110),
    }


def _is_note_payload(payload: Any) -> bool:
    if not isinstance(payload, dict) or not isinstance(payload.get("audio_meta"), dict):
        return False
    markdown = payload.get("markdown")
    if isinstance(markdown, str):
        return True
    return isinstance(markdown, list) and any(
        isinstance(item, dict) and isinstance(item.get("content"), str)
        for item in markdown
    )


def _is_sidecar(name: str) -> bool:
    return name.endswith((".status.json", "_audio.json", "_transcript.json"))


def _transcript_segments(transcript: Any) -> list[dict[str, Any]]:
    raw_segments = transcript.get("segments", []) if isinstance(transcript, dict) else transcript
    if not isinstance(raw_segments, list):
        return []
    result: list[dict[str, Any]] = []
    for item in raw_segments:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        try:
            start = max(0.0, float(item.get("start") or 0))
            end = max(start, float(item.get("end") or start))
        except (TypeError, ValueError):
            continue
        result.append({"start": start, "end": end, "text": text})
    return result


def _merge_transcript_segments(
    segments: list[dict[str, Any]],
    *,
    target_seconds: float = 14,
    target_chars: int = 180,
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for segment in segments:
        if current is None:
            current = dict(segment)
            continue
        duration = float(current["end"]) - float(current["start"])
        if duration < target_seconds and len(str(current["text"])) < target_chars:
            current["end"] = segment["end"]
            current["text"] = f"{current['text']} {segment['text']}".strip()
        else:
            merged.append(current)
            current = dict(segment)
    if current is not None:
        merged.append(current)
    return merged


def _parse_chapters(markdown: str) -> list[dict[str, Any]]:
    matches = list(_HEADING_RE.finditer(markdown))
    if not matches:
        title = "完整笔记"
        return [
            {
                "id": _chapter_id(0, title),
                "title": title,
                "start_seconds": 0,
                "content": markdown,
                "order": 0,
            }
        ] if markdown else []
    chapters: list[dict[str, Any]] = []
    inherited_start = 0.0
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(markdown)
        content = markdown[match.start():end].strip()
        parsed_time = _first_timestamp(content)
        if parsed_time is not None:
            inherited_start = parsed_time
        title = match.group(1).strip()
        chapters.append(
            {
                "id": _chapter_id(index, title),
                "title": title,
                "start_seconds": inherited_start,
                "content": content,
                "order": index,
            }
        )
    return chapters


def _chapter_id(index: int, title: str) -> str:
    digest = hashlib.sha1(title.encode("utf-8")).hexdigest()[:8]
    return f"chapter-{index}-{digest}"


def _first_timestamp(text: str) -> float | None:
    match = _TIME_RE.search(text)
    if not match:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    seconds = int(match.group(3) or 0)
    return float(hours * 3600 + minutes * 60 + seconds)


def _chapter_at(chapters: list[dict[str, Any]], at_seconds: float) -> dict[str, Any] | None:
    if not chapters:
        return None
    selected = chapters[0]
    for chapter in chapters:
        if float(chapter.get("start_seconds") or 0) <= at_seconds:
            selected = chapter
        else:
            break
    return selected


def _related_note_context(
    chapters: list[dict[str, Any]],
    current: dict[str, Any] | None,
    question: str,
) -> list[dict[str, Any]]:
    if not chapters:
        return []
    current_order = int((current or {}).get("order") or 0)
    terms = {token.lower() for token in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}|[\u4e00-\u9fff]{2,6}", question)}
    ranked: list[tuple[int, int, dict[str, Any]]] = []
    for chapter in chapters:
        text = f"{chapter.get('title', '')}\n{chapter.get('content', '')}".lower()
        keyword_score = sum(1 for term in terms if term in text)
        distance = abs(int(chapter.get("order") or 0) - current_order)
        ranked.append((keyword_score, -distance, chapter))
    ranked.sort(key=lambda item: (item[0], item[1]), reverse=True)
    selected: list[dict[str, Any]] = []
    if current:
        selected.append(current)
    for _, _, chapter in ranked:
        if chapter.get("id") not in {item.get("id") for item in selected}:
            selected.append(chapter)
        if len(selected) >= 4:
            break
    return [
        {
            "id": item.get("id"),
            "title": item.get("title"),
            "start_seconds": item.get("start_seconds"),
            "content": str(item.get("content") or "")[:7000],
        }
        for item in selected
    ]


def _validated_revision(
    raw: Any,
    chapters: list[dict[str, Any]],
    current_chapter: dict[str, Any] | None,
    *,
    source_message_id: str,
    at_seconds: float,
    version_id: str,
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    action = str(raw.get("action") or "none").strip().lower()
    if action == "none":
        return None
    if action not in {"append", "insert_after", "replace"}:
        action = "append"
    content = str(raw.get("content") or "").strip()
    if not content:
        return None
    anchor = str(
        raw.get("anchor")
        or raw.get("target_text")
        or raw.get("target_excerpt")
        or raw.get("replace_target")
        or ""
    ).strip()[:1000]
    if action in {"insert_after", "replace"} and not anchor:
        action = "append"
    chapter_ids = {chapter["id"] for chapter in chapters}
    target_id = str(raw.get("chapter_id") or "")
    if target_id not in chapter_ids:
        target_id = str((current_chapter or {}).get("id") or (chapters[0]["id"] if chapters else ""))
    if not target_id:
        return None
    target = next((chapter for chapter in chapters if chapter["id"] == target_id), current_chapter or {})
    return {
        "id": f"revision-{uuid4().hex}",
        "action": action,
        "chapter_id": target_id,
        "chapter_title": str(target.get("title") or raw.get("heading") or "笔记"),
        "heading": str(raw.get("heading") or "补充理解").strip(),
        "content": content,
        "anchor": anchor,
        "reason": str(raw.get("reason") or "根据本次问答补充关键理解。 ").strip(),
        "status": "proposed",
        "source_message_id": source_message_id,
        "at_seconds": at_seconds,
        "created_at": int(time.time() * 1000),
        "version_id": version_id,
    }


def _find_revision(state: dict[str, Any], revision_id: str) -> dict[str, Any]:
    revision = next((item for item in state.get("revisions", []) if item.get("id") == revision_id), None)
    if not revision:
        raise VideoLearningError("没有找到这条笔记建议。")
    return revision


def _apply_markdown_revision(markdown: str, revision: dict[str, Any], marker: str) -> str:
    chapters = _parse_chapters(markdown)
    target = next((item for item in chapters if item["id"] == revision.get("chapter_id")), None)
    if not target:
        raise VideoLearningError("原笔记章节已经变化，请重新提问后再写入。")
    matches = list(_HEADING_RE.finditer(markdown))
    order = int(target["order"])
    if not matches:
        start, end = 0, len(markdown)
    else:
        start = matches[order].start()
        end = matches[order + 1].start() if order + 1 < len(matches) else len(markdown)
    content = _normalize_revision_markdown(str(revision.get("content") or "").strip())
    heading = str(revision.get("heading") or "").strip()
    action = revision.get("action")

    # Appended and inserted material is a self-contained note.  A replacement
    # is already a rewrite of the selected block, so do not add another
    # heading that would duplicate the original explanation.
    if action != "replace" and heading and not content.lstrip().startswith("#"):
        content = f"### {heading}\n\n{content}"
    replacement = f"{marker}\n{content}".strip()
    anchor = str(revision.get("anchor") or "").strip()
    anchor_range = _find_markdown_anchor(markdown[start:end], anchor) if anchor else None

    if action == "replace" and anchor_range:
        local_start, local_end = _markdown_block_bounds(
            markdown[start:end],
            anchor_range[0],
            anchor_range[1],
        )
        original_block = markdown[start + local_start:start + local_end].strip()
        # Keep the original block heading when the model rewrites only its
        # body paragraph.
        heading_match = re.match(r"^(\s*#{1,6}\s+.+?)(?:\n|$)", original_block)
        if heading_match and not content.lstrip().startswith("#"):
            replacement = f"{marker}\n{heading_match.group(1).strip()}\n\n{content}".strip()
        return markdown[:start + local_start] + replacement + markdown[start + local_end:]

    if action == "insert_after" and anchor_range:
        _, local_end = _markdown_block_bounds(
            markdown[start:end],
            anchor_range[0],
            anchor_range[1],
        )
        insertion = start + local_end
        return markdown[:insertion].rstrip() + f"\n\n{replacement}\n" + markdown[insertion:].lstrip("\n")

    if action in {"replace", "insert_after"}:
        raise VideoLearningError("无法在原笔记中定位这条建议的插入位置，请重新提问生成建议后再写入。")

    return markdown[:end].rstrip() + f"\n\n{replacement}\n" + markdown[end:].lstrip("\n")


def _find_markdown_anchor(text: str, anchor: str) -> tuple[int, int] | None:
    """Find an exact, text, or image anchor inside a chapter.

    Models often identify a screenshot by its Markdown line, URL, or alt text
    rather than quoting the whole line. Treat all three forms as the same
    anchor so ``insert_after`` can place a revision directly after the image.
    """
    if not anchor:
        return None
    exact = text.find(anchor)
    if exact >= 0:
        return exact, exact + len(anchor)
    words = [re.escape(part) for part in re.split(r"\s+", anchor.strip()) if part]
    match = re.search(r"\s+".join(words), text, flags=re.MULTILINE) if words else None
    if match:
        return match.start(), match.end()

    # Some OpenAI-compatible providers double-escape JSON newlines and return
    # the two literal characters ``\n`` inside an otherwise valid anchor.  The
    # note contains real line breaks, so retry with those escape tokens
    # normalized before treating the anchor as stale.  Exact/raw matching above
    # stays first so legitimate LaTeX commands such as ``\nabla`` are preserved.
    linebreak_anchor = anchor.replace("\\n", "\n")
    if linebreak_anchor != anchor:
        exact = text.find(linebreak_anchor)
        if exact >= 0:
            return exact, exact + len(linebreak_anchor)
        words = [re.escape(part) for part in re.split(r"\s+", linebreak_anchor.strip()) if part]
        match = re.search(r"\s+".join(words), text, flags=re.MULTILINE) if words else None
        if match:
            return match.start(), match.end()

    image_re = re.compile(r"(?m)^[ \t]*(?:[-*+]\s+)?!\[(?P<alt>[^\]]*)\]\((?P<url>[^)\s]+)(?:\s+[^)]*)?\)[ \t]*$")
    anchor_image = re.search(r"!\[(?P<alt>[^\]]*)\]\((?P<url>[^)\s]+)", anchor)
    anchor_alt = _normalize_anchor_text(anchor_image.group("alt")) if anchor_image else _normalize_anchor_text(anchor)
    anchor_url = anchor_image.group("url").strip() if anchor_image else ""
    for image in image_re.finditer(text):
        candidate_alt = _normalize_anchor_text(image.group("alt"))
        candidate_url = image.group("url").strip()
        candidate_line = _normalize_anchor_text(image.group(0))
        if anchor_image:
            if candidate_line == _normalize_anchor_text(anchor) or (
                anchor_alt and candidate_alt == anchor_alt and (not anchor_url or candidate_url == anchor_url)
            ):
                return image.start(), image.end()
        elif (
            (anchor_url and candidate_url == anchor_url)
            or (anchor_alt and candidate_alt == anchor_alt)
            or (anchor_alt and anchor_alt in candidate_line)
        ):
            return image.start(), image.end()
    return None


def _normalize_anchor_text(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())


def _normalize_revision_markdown(value: str) -> str:
    """Repair model-produced literal newline escapes without touching LaTeX."""
    normalized = value.replace("\\[\\n", "\\[\n").replace("\\]\\n", "\\]\n")
    return re.sub(
        r"\\n(?=(?:\\[\[\]]|[#>*+\-]|\d+[.)]?\s|[A-Z\u4e00-\u9fff]))",
        "\n",
        normalized,
    )


def _markdown_block_bounds(text: str, start_offset: int, end_offset: int | None = None) -> tuple[int, int]:
    """Return Markdown block bounds covering the complete anchor range."""
    start_offset = max(0, start_offset)
    anchor_end = max(start_offset, end_offset if end_offset is not None else start_offset)
    start_separator = text.rfind("\n\n", 0, start_offset)
    start = start_separator + 2 if start_separator >= 0 else 0
    end_separator = text.find("\n\n", anchor_end)
    end = end_separator if end_separator >= 0 else len(text)
    return start, end


def _embed_url(platform: str, video_id: str) -> str:
    if platform.lower() == "bilibili" and video_id:
        return f"https://player.bilibili.com/player.html?bvid={video_id}&high_quality=1&danmaku=0&autoplay=0"
    return ""


def _nearest_markdown_screenshot(root: Path, markdown: str, at_seconds: float) -> tuple[Path, float] | None:
    token_re = re.compile(
        r"(?:Content-)?\[(?:(\d+):)?(\d{1,2}):(\d{2})(?:\.\d+)?\]"
        r"|!\[[^\]]*\]\((/static/screenshots/[^)\s]+)\)",
        re.IGNORECASE,
    )
    current_seconds = 0.0
    candidates: list[tuple[Path, float]] = []
    static_root = (root / "backend" / "static").resolve()
    for match in token_re.finditer(markdown):
        relative = match.group(4)
        if relative:
            path = (static_root / relative.removeprefix("/static/")).resolve()
            if path.is_file() and static_root in path.parents:
                candidates.append((path, current_seconds))
            continue
        hours = int(match.group(1) or 0)
        current_seconds = float(hours * 3600 + int(match.group(2) or 0) * 60 + int(match.group(3) or 0))
    if not candidates:
        return None
    return min(candidates, key=lambda item: abs(item[1] - float(at_seconds)))


def _image_data_url(path: Path) -> str:
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def _write_data_url(path: Path, data_url: str) -> None:
    try:
        header, encoded = data_url.split(",", 1)
        if not header.startswith("data:image/") or ";base64" not in header:
            raise ValueError("unsupported data URL")
        content = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError, binascii.Error) as exc:
        raise RuntimeError("无法保存时间点画面。") from exc
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("wb", delete=False, dir=str(path.parent), suffix=".tmp") as handle:
        handle.write(content)
        temp_path = Path(handle.name)
    temp_path.replace(path)


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, dir=str(path.parent), suffix=".tmp") as handle:
        handle.write(content)
        temp_path = Path(handle.name)
    temp_path.replace(path)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    _atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2))
