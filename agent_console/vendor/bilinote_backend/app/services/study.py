from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import subprocess
from typing import Any
from pathlib import Path
from urllib.parse import urlparse

from openai import BadRequestError
import yt_dlp

from app.db.model_dao import get_all_models
from app.gpt.provider.OpenAI_compatible_provider import OpenAICompatibleProvider
from app.services.provider import ProviderService
from app.utils.path_helper import get_data_dir
from app.utils.video_identity import video_cache_key


class StudyAssistantService:
    """Use BiliNote's saved providers for grounded video-learning dialogue."""

    @staticmethod
    def model_options() -> list[dict[str, str]]:
        options: list[dict[str, str]] = []
        for model in get_all_models() or []:
            provider_id = str(model.get("provider_id") or "")
            model_name = str(model.get("model_name") or "").strip()
            provider = ProviderService.get_provider_by_id(provider_id)
            if not provider or not model_name or not provider.get("enabled", 1):
                continue
            if not str(provider.get("api_key") or "").strip():
                continue
            options.append(
                {
                    "provider_id": provider_id,
                    "provider_name": str(provider.get("name") or "自定义模型"),
                    "model_name": model_name,
                }
            )
        return sorted(
            options,
            key=lambda item: (
                0 if "openai" in item["provider_name"].lower()
                or item["model_name"].lower().startswith("gpt") else 1,
                item["provider_name"].lower(),
                item["model_name"].lower(),
            ),
        )

    @classmethod
    def chat(cls, request: dict[str, Any]) -> dict[str, Any]:
        provider, model_name = cls._resolve_model(
            str(request.get("provider_id") or ""),
            str(request.get("model_name") or ""),
        )
        client = OpenAICompatibleProvider(
            api_key=str(provider["api_key"]),
            base_url=str(provider.get("base_url") or ""),
        ).get_client
        include_frame = bool(str(request.get("frame_data_url") or "").startswith("data:image/"))
        messages = cls._messages(request, include_frame=include_frame)
        completion_request: dict[str, Any] = {
            "model": model_name,
            "messages": messages,
            "temperature": 0.2,
        }
        while True:
            try:
                response = client.chat.completions.create(**completion_request)
                break
            except BadRequestError as error:
                if "temperature" in str(error).lower() and "temperature" in completion_request:
                    completion_request.pop("temperature", None)
                    continue
                if include_frame:
                    include_frame = False
                    completion_request["messages"] = cls._messages(request, include_frame=False)
                    continue
                raise
        content = response.choices[0].message.content
        parsed = cls._parse_json(str(content or ""))
        parsed["model"] = {
            "provider_id": str(provider.get("id") or ""),
            "provider_name": str(provider.get("name") or ""),
            "model_name": model_name,
        }
        parsed["visual_context_used"] = include_frame
        return parsed

    @staticmethod
    def capture_frame(request: dict[str, Any]) -> dict[str, Any]:
        at_seconds = max(0, float(request.get("at_seconds") or 0))
        source_url = str(request.get("source_url") or "").strip()
        local_path = Path(str(request.get("local_video_path") or "")).expanduser()
        platform = str(request.get("platform") or ("local" if local_path.is_file() else "unknown"))
        identity_source = str(local_path) if local_path.is_file() else source_url
        if not identity_source:
            raise ValueError("缺少用于缓存当前视频的来源")
        cache_key = video_cache_key(identity_source, platform)
        frame_dir = Path(get_data_dir()) / "video-cache" / platform.lower() / cache_key / "study_frames"
        frame_dir.mkdir(parents=True, exist_ok=True)
        frame_path = frame_dir / f"frame-{int(at_seconds * 1000):012d}.jpg"
        if not frame_path.is_file():
            if local_path.is_file():
                source = str(local_path.resolve())
                headers: dict[str, str] = {}
            else:
                if urlparse(source_url).scheme not in {"http", "https"}:
                    raise ValueError("当前视频没有可用于截帧的本地文件或来源链接。")
                options: dict[str, Any] = {
                    "format": "bv*[ext=mp4]/bestvideo/best",
                    "skip_download": True,
                    "quiet": True,
                    "no_warnings": True,
                    "noplaylist": True,
                }
                cookie_path = Path(os.getenv("BILIBILI_COOKIES_FILE", "cookies.txt"))
                if cookie_path.is_file():
                    options["cookiefile"] = str(cookie_path.resolve())
                with yt_dlp.YoutubeDL(options) as downloader:
                    info = downloader.extract_info(source_url, download=False)
                source = str(info.get("url") or "")
                headers = info.get("http_headers") if isinstance(info.get("http_headers"), dict) else {}
                if not source:
                    raise ValueError("无法解析当前视频的画面地址。")
            command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{at_seconds:.3f}"]
            if headers:
                header_text = "".join(f"{key}: {value}\r\n" for key, value in headers.items() if value)
                if header_text:
                    command.extend(["-headers", header_text])
            command.extend(["-i", source, "-frames:v", "1", "-q:v", "3", "-y", str(frame_path)])
            result = subprocess.run(command, capture_output=True, text=True, timeout=60)
            if result.returncode != 0 or not frame_path.is_file():
                frame_path.unlink(missing_ok=True)
                raise ValueError(f"无法取得当前时间点画面：{result.stderr[-400:] or 'ffmpeg 截帧失败'}")
        mime_type = mimetypes.guess_type(frame_path.name)[0] or "image/jpeg"
        encoded = base64.b64encode(frame_path.read_bytes()).decode("ascii")
        return {
            "at_seconds": at_seconds,
            "mime_type": mime_type,
            "data_url": f"data:{mime_type};base64,{encoded}",
            "file_path": str(frame_path.resolve()),
            "cache_key": cache_key,
            "source": "exact_frame",
        }

    @classmethod
    def _resolve_model(cls, provider_id: str, model_name: str) -> tuple[dict[str, Any], str]:
        options = cls.model_options()
        selected = next(
            (
                item
                for item in options
                if (not provider_id or item["provider_id"] == provider_id)
                and (not model_name or item["model_name"] == model_name)
            ),
            None,
        )
        if selected is None:
            if provider_id and model_name:
                raise ValueError("选择的模型不可用，请在 BiliNote 模型设置中检查 API Key 和模型名称。")
            selected = options[0] if options else None
        if selected is None:
            raise ValueError("还没有可用模型，请先在 BiliNote 中配置供应商、API Key 和模型。")
        provider = ProviderService.get_provider_by_id(selected["provider_id"])
        if not provider:
            raise ValueError("没有找到所选模型供应商。")
        return provider, selected["model_name"]

    @staticmethod
    def _messages(request: dict[str, Any], *, include_frame: bool = True) -> list[dict[str, Any]]:
        outline = request.get("chapter_outline") if isinstance(request.get("chapter_outline"), list) else []
        chapter = request.get("current_chapter") if isinstance(request.get("current_chapter"), dict) else {}
        note_context = request.get("note_context") if isinstance(request.get("note_context"), list) else []
        transcript = request.get("transcript_context") if isinstance(request.get("transcript_context"), list) else []
        conversation = request.get("conversation") if isinstance(request.get("conversation"), list) else []

        transcript_text = "\n".join(
            f"[{_format_time(item.get('start'))}–{_format_time(item.get('end'))}] {str(item.get('text') or '').strip()}"
            for item in transcript[:30]
            if isinstance(item, dict) and str(item.get("text") or "").strip()
        )
        outline_text = "\n".join(
            f"- {item.get('id')}: {item.get('title')}（{_format_time(item.get('start_seconds'))}）"
            for item in outline[:80]
            if isinstance(item, dict)
        )
        recent_dialogue = "\n".join(
            f"{('用户' if item.get('role') == 'user' else '助手')}: {str(item.get('content') or '')[:1200]}"
            for item in conversation[-8:]
            if isinstance(item, dict) and item.get("role") in {"user", "assistant"}
        )
        chapter_content = str(chapter.get("content") or "")[:14000]
        related_notes = "\n\n".join(
            f"### {item.get('title', '相关章节')}\n{str(item.get('content') or '')[:5000]}"
            for item in note_context[:4]
            if isinstance(item, dict) and item.get("id") != chapter.get("id")
        )
        question = str(request.get("question") or "").strip()
        at_seconds = _format_time(request.get("at_seconds"))

        system = """你是个人科研工作台中的视频学习助手。你的回答必须以给出的转写和笔记为依据；转写可能有识别错误，要结合上下文纠正概念，但不要虚构视频未涉及的内容。

你同时负责把问答中真正新增、值得长期保留的理解整理成笔记建议。不要复制整段对话，不要写“用户问/助手答”，而要提炼成自然融入原笔记的知识点、推导、辨析或例子。若没有新增价值，note_revision.action 必须为 none。

只返回一个合法 JSON 对象，不要使用 Markdown 代码围栏，结构必须是：
{
  "answer": "直接回答用户的问题，可使用 Markdown",
  "understanding": "一句话说明你如何理解问题与视频片段的联系",
  "note_revision": {
    "action": "append|insert_after|replace|none",
    "anchor": "原笔记中需要插入或改写的准确原文片段；也可以是完整图片 Markdown 行（例如 ![说明](/static/screenshots/...)），没有明确位置时留空",
    "chapter_id": "必须取自章节目录；none 时可为空",
    "heading": "适合放入笔记的小标题",
    "content": "已经整理好的 Markdown 笔记内容，不包含对话措辞",
    "reason": "为什么值得写入以及放在这里的原因"
  }
}

优先使用 insert_after 或 replace 处理能对应到原笔记位置的内容；只有确实没有可靠锚点的新概念才使用 append。"""
        user = f"""视频时间点：{at_seconds}

章节目录：
{outline_text or '（无目录）'}

当前章节：{chapter.get('id', '')} / {chapter.get('title', '')}
{chapter_content or '（当前章节为空）'}

已有笔记中的相邻或相关章节：
{related_notes or '（当前章节已包含主要相关笔记）'}

时间点附近转写：
{transcript_text or '（此时间点附近没有转写）'}

最近对话：
{recent_dialogue or '（这是本次学习的第一个问题）'}

用户问题：
{question}"""
        system += """
The following placement policy takes precedence over any earlier generic
append preference for note_revision:
- Use insert_after when the new understanding belongs immediately after an
  existing definition, claim, derivation, or example. Set anchor to an exact
  excerpt copied from the current chapter (no ellipsis).
- Images are valid anchors too. If the new understanding explains a screenshot,
  diagram, formula board, or code frame, use insert_after and set anchor to the
  complete Markdown image line (for example `![caption](/static/screenshots/...)`).
  Keep the original image in place; do not replace it with a textual reference.
- Use replace only when an existing paragraph is incomplete, misleading, or
  can be materially improved. Set anchor to the exact paragraph to rewrite
  and make content the complete replacement Markdown block.
- Use append only for a genuinely new standalone concept with no clear anchor.
If you cannot identify an exact anchor, choose append instead of guessing.
"""
        user_content: Any = user
        frame_data_url = str(request.get("frame_data_url") or "")
        if include_frame and frame_data_url.startswith("data:image/"):
            user_content = [
                {"type": "text", "text": user + "\n\n上图是该时间点自动截取的画面，请结合画面细节理解语境。"},
                {"type": "image_url", "image_url": {"url": frame_data_url, "detail": "auto"}},
            ]
        return [{"role": "system", "content": system}, {"role": "user", "content": user_content}]

    @staticmethod
    def _parse_json(content: str) -> dict[str, Any]:
        cleaned = content.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        payload = _loads_model_json(cleaned)
        if not isinstance(payload, dict) or not str(payload.get("answer") or "").strip():
            raise ValueError("模型返回缺少有效回答，请重试。")
        revision = payload.get("note_revision")
        if not isinstance(revision, dict):
            revision = {"action": "none", "chapter_id": "", "heading": "", "content": "", "reason": ""}
        action = str(revision.get("action") or "none").lower()
        if action not in {"append", "insert_after", "replace", "none"}:
            action = "none"
        revision["action"] = action
        revision["anchor"] = str(
            revision.get("anchor")
            or revision.get("target_text")
            or revision.get("target_excerpt")
            or revision.get("replace_target")
            or ""
        ).strip()[:1000]
        payload["note_revision"] = revision
        payload["answer"] = str(payload["answer"]).strip()
        payload["understanding"] = str(payload.get("understanding") or "").strip()
        return payload


def _loads_model_json(content: str) -> dict[str, Any]:
    candidates = [content]
    match = re.search(r"\{.*\}", content, flags=re.DOTALL)
    if match and match.group(0) != content:
        candidates.append(match.group(0))

    last_error: json.JSONDecodeError | None = None
    for candidate in candidates:
        repaired = _escape_model_json_backslashes(candidate)
        for text in (candidate, repaired):
            try:
                payload = json.loads(text, strict=False)
            except json.JSONDecodeError as error:
                last_error = error
                continue
            if isinstance(payload, dict):
                return payload
    if last_error:
        raise ValueError(f"模型没有按要求返回结构化结果：{last_error.msg}") from last_error
    raise ValueError("模型没有按要求返回结构化结果，请重试。")


def _escape_model_json_backslashes(content: str) -> str:
    r"""Repair common LLM JSON where Markdown/LaTeX uses bare backslashes.

    Models often emit ``\pi`` or ``\frac`` directly inside a JSON string. The
    first is an invalid JSON escape, while commands such as ``\beta`` can be
    silently decoded as a control character. Preserve already escaped
    backslashes and valid single-character JSON escapes.
    """

    return re.sub(
        r'(?<!\\)\\(?=(?:[A-Za-z]{2,}|(?!["\\/bfnrt]|u[0-9A-Fa-f]{4})))',
        r"\\\\",
        content,
    )


def _format_time(value: Any) -> str:
    try:
        seconds = max(0, int(float(value or 0)))
    except (TypeError, ValueError):
        seconds = 0
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"
