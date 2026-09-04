from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent_console.server import create_app
from agent_console.video_learning import VideoLearningError, VideoLearningService, _apply_markdown_revision, _parse_chapters


class FakeBiliNoteBridge:
    def __init__(self, note_dir: Path) -> None:
        self._note_dir = note_dir
        self.requests: list[dict] = []

    def note_output_dir(self) -> Path:
        return self._note_dir

    def status(self) -> dict:
        return {"available": True, "ready": True}

    def study_options(self) -> list[dict[str, str]]:
        return [
            {"provider_id": "provider-qwen", "provider_name": "Qwen", "model_name": "qwen3.5-flash"},
            {"provider_id": "provider-1", "provider_name": "OpenAI", "model_name": "gpt-5"},
        ]

    def study_chat(self, payload: dict) -> dict:
        self.requests.append(payload)
        return {
            "answer": "重参数化把随机性移到独立噪声 ε 上，因此梯度仍可传回编码器。",
            "understanding": "问题对应当前 VAE 章节的采样可导性。",
            "note_revision": {
                "action": "append",
                "chapter_id": payload["current_chapter"]["id"],
                "heading": "为什么需要重参数化",
                "content": "将 $z=\\mu+\\sigma\\epsilon$ 后，随机采样与参数计算被分离，梯度可以经过 $\\mu$ 和 $\\sigma$ 回传。",
                "reason": "补足了原笔记中采样可导性的因果解释。",
            },
        }


def write_note(note_dir: Path) -> str:
    note_dir.mkdir(parents=True)
    session_id = "lesson-vae"
    payload = {
        "markdown": "# VAE 课程\n\n## 1. 基本架构\n\n*Content-[01:00]*\n\n编码器输出均值和方差。\n\n## 2. 重参数化\n\n*Content-[05:20]*\n\n采样需要可导。\n",
        "transcript": {
            "language": "zh",
            "segments": [
                {"start": 310, "end": 320, "text": "采样操作本身不可导"},
                {"start": 320, "end": 332, "text": "所以把随机性放到标准高斯噪声里面"},
            ],
        },
        "audio_meta": {
            "title": "现代深度学习：VAE",
            "duration": 900,
            "platform": "bilibili",
            "video_id": "BV1TEST",
            "raw_info": {"webpage_url": "https://www.bilibili.com/video/BV1TEST"},
        },
    }
    (note_dir / f"{session_id}.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    (note_dir / f"{session_id}_markdown.md").write_text(payload["markdown"], encoding="utf-8")
    return session_id


def write_versioned_note(note_dir: Path) -> str:
    session_id = write_note(note_dir)
    path = note_dir / f"{session_id}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    latest = payload["markdown"]
    payload["markdown"] = [
        {
            "ver_id": "version-latest",
            "content": latest.replace("# VAE", "# VAE 最新版"),
            "style": "detail",
            "model_name": "gpt-5",
            "created_at": "2026-08-14T10:00:00+08:00",
        },
        {
            "ver_id": "version-earlier",
            "content": latest.replace("# VAE", "# VAE 早期版").replace("采样需要可导", "早期解释还不完整"),
            "style": "simple",
            "model_name": "gpt-4.1",
            "created_at": "2026-08-13T10:00:00+08:00",
        },
    ]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return session_id


def test_library_and_session_map_bilinote_output_to_learning_domain(tmp_path: Path) -> None:
    note_dir = tmp_path / "note_results"
    session_id = write_note(note_dir)
    service = VideoLearningService(FakeBiliNoteBridge(note_dir))

    library = service.library()
    session = service.session(session_id)

    assert library["count"] == 1
    assert library["sessions"][0]["title"] == "现代深度学习：VAE"
    assert session["chapters"][1]["title"] == "2. 重参数化"
    assert session["chapters"][1]["start_seconds"] == 320
    assert session["transcript"][0]["start"] == 310
    assert session["model_options"][0]["model_name"] == "gpt-5"


def test_time_anchored_chat_creates_a_reviewable_note_revision(tmp_path: Path) -> None:
    note_dir = tmp_path / "note_results"
    session_id = write_note(note_dir)
    bridge = FakeBiliNoteBridge(note_dir)
    service = VideoLearningService(bridge)

    result = service.ask(session_id, at_seconds=325, question="为什么这个技巧可以让采样可导？")

    assert result["assistant_message"]["content"].startswith("重参数化")
    assert result["revision"]["status"] == "proposed"
    assert result["revision"]["chapter_title"] == "2. 重参数化"
    assert bridge.requests[0]["transcript_context"][0]["text"].startswith("采样操作")
    assert bridge.requests[0]["current_chapter"]["title"] == "2. 重参数化"
    assert bridge.requests[0]["note_context"][0]["title"] == "2. 重参数化"
    assert result["user_message"]["context"]["notes"][0]["title"] == "2. 重参数化"
    assert result["user_message"]["context"]["note_version"]


def test_chat_can_keep_transcript_context_without_capturing_a_frame(tmp_path: Path) -> None:
    note_dir = tmp_path / "note_results"
    session_id = write_note(note_dir)
    bridge = FakeBiliNoteBridge(note_dir)
    service = VideoLearningService(bridge)

    result = service.ask(session_id, at_seconds=325, question="这个概念和画面无关", include_frame=False)

    assert result["user_message"]["context"]["frame"] is None
    assert bridge.requests[0]["frame_data_url"] == ""
    assert bridge.requests[0]["transcript_context"]


def test_apply_revision_updates_both_note_files_once_and_keeps_backup(tmp_path: Path) -> None:
    note_dir = tmp_path / "note_results"
    session_id = write_note(note_dir)
    service = VideoLearningService(FakeBiliNoteBridge(note_dir))
    chat = service.ask(session_id, at_seconds=325, question="为什么采样可导？")
    revision_id = chat["revision"]["id"]

    first = service.apply_revision(session_id, revision_id)
    second = service.apply_revision(session_id, revision_id)
    note_json = json.loads((note_dir / f"{session_id}.json").read_text(encoding="utf-8"))
    markdown_file = (note_dir / f"{session_id}_markdown.md").read_text(encoding="utf-8")

    assert first["revision"]["status"] == "applied"
    assert second["revision"]["status"] == "applied"
    assert note_json["markdown"] == markdown_file
    assert note_json["markdown"].count(f"clideck:revision:{revision_id}") == 1
    assert "### 为什么需要重参数化" in note_json["markdown"]
    assert list((note_dir / ".clideck-study" / "backups").glob("*.md"))


def test_applied_note_revision_is_loaded_as_context_for_the_next_question(tmp_path: Path) -> None:
    note_dir = tmp_path / "note_results"
    session_id = write_note(note_dir)
    bridge = FakeBiliNoteBridge(note_dir)
    service = VideoLearningService(bridge)

    first = service.ask(session_id, at_seconds=325, question="为什么采样可导？")
    first_note_version = first["user_message"]["context"]["note_version"]
    service.apply_revision(session_id, first["revision"]["id"])
    second = service.ask(session_id, at_seconds=325, question="这和梯度回传有什么关系？")

    assert "### 为什么需要重参数化" in bridge.requests[1]["current_chapter"]["content"]
    assert any(
        "### 为什么需要重参数化" in item["content"]
        for item in bridge.requests[1]["note_context"]
    )
    assert second["user_message"]["context"]["note_version"] != first_note_version


def test_video_learning_routes_delegate_to_deep_module(tmp_path: Path) -> None:
    note_dir = tmp_path / "note_results"
    session_id = write_note(note_dir)
    service = VideoLearningService(FakeBiliNoteBridge(note_dir))
    app = create_app()
    app.state.video_learning = service
    client = TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 42000))

    assert client.get("/api/video-learning/library").json()["count"] == 1
    response = client.post(
        f"/api/video-learning/sessions/{session_id}/chat",
        json={"at_seconds": 325, "question": "为什么可导？"},
    )
    assert response.status_code == 200
    assert response.json()["revision"]["status"] == "proposed"


def test_bilinote_versions_are_persisted_and_can_be_switched(tmp_path: Path) -> None:
    note_dir = tmp_path / "note_results"
    session_id = write_versioned_note(note_dir)
    service = VideoLearningService(FakeBiliNoteBridge(note_dir))

    latest = service.session(session_id)
    earlier = service.session(session_id, version_id="version-earlier")
    state = json.loads((note_dir / ".clideck-study" / f"{session_id}.json").read_text(encoding="utf-8"))

    assert latest["selected_version_id"] == "version-latest"
    assert latest["versions"][0]["label"] == "版本 2"
    assert latest["version_count"] == 2
    assert "最新版" in latest["markdown"]
    assert earlier["selected_version_id"] == "version-earlier"
    assert "早期版" in earlier["markdown"]
    assert state["schema"] == 2
    assert len(state["versions"]) == 2


def test_chat_history_and_revision_are_bound_to_the_selected_version(tmp_path: Path) -> None:
    note_dir = tmp_path / "note_results"
    session_id = write_versioned_note(note_dir)
    bridge = FakeBiliNoteBridge(note_dir)
    service = VideoLearningService(bridge)

    service.ask(session_id, at_seconds=325, question="最新版怎么解释？", version_id="version-latest")
    earlier_chat = service.ask(session_id, at_seconds=325, question="早期版还缺什么？", version_id="version-earlier")

    latest = service.session(session_id, version_id="version-latest")
    earlier = service.session(session_id, version_id="version-earlier")
    assert bridge.requests[0]["version_id"] == "version-latest"
    assert bridge.requests[1]["version_id"] == "version-earlier"
    assert bridge.requests[1]["conversation"] == []
    assert len(latest["messages"]) == 2
    assert len(earlier["messages"]) == 2
    assert earlier_chat["revision"]["version_id"] == "version-earlier"

    result = service.apply_revision(session_id, earlier_chat["revision"]["id"])
    payload = json.loads((note_dir / f"{session_id}.json").read_text(encoding="utf-8"))
    latest_source = next(item for item in payload["markdown"] if item["ver_id"] == "version-latest")
    earlier_source = next(item for item in payload["markdown"] if item["ver_id"] == "version-earlier")
    assert result["session"]["selected_version_id"] == "version-earlier"
    assert "clideck:revision" not in latest_source["content"]
    assert "clideck:revision" in earlier_source["content"]


def test_external_regeneration_is_archived_as_a_new_local_version(tmp_path: Path) -> None:
    note_dir = tmp_path / "note_results"
    session_id = write_note(note_dir)
    service = VideoLearningService(FakeBiliNoteBridge(note_dir))

    original = service.session(session_id)
    original_version_id = original["selected_version_id"]
    path = note_dir / f"{session_id}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["markdown"] += "\n\n## 3. 新生成的补充\n\n这是重新生成后的内容。\n"
    payload["created_at"] = "2026-08-15T10:00:00+08:00"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    regenerated = service.session(session_id)
    archived = service.session(session_id, version_id=original_version_id)
    assert regenerated["version_count"] == 2
    assert regenerated["selected_version_id"] != original_version_id
    assert "新生成的补充" in regenerated["markdown"]
    assert "新生成的补充" not in archived["markdown"]
def test_insert_after_revision_uses_the_anchored_markdown_block() -> None:
    markdown = "## Core idea\n\nThe encoder maps x to z.\n\nThe decoder reconstructs x.\n\n## Next idea\n\nAnother section."
    chapter = _parse_chapters(markdown)[0]
    updated = _apply_markdown_revision(
        markdown,
        {
            "action": "insert_after",
            "chapter_id": chapter["id"],
            "heading": "Why this matters",
            "content": "The latent variable keeps the reconstruction path differentiable.",
            "anchor": "The encoder maps x to z.",
        },
        "<!-- clideck:revision:test-insert -->",
    )

    assert updated.index("Why this matters") < updated.index("The decoder reconstructs x.")
    assert updated.index("Why this matters") > updated.index("The encoder maps x to z.")


def test_insert_after_revision_uses_the_end_of_a_multiblock_anchor() -> None:
    markdown = "## Core idea\n\nMLP FLOPs approximately:\n\n\\[\n\\text{flops}_{MLP} \\approx 6BTDF\n\\]\n\nMemory traffic follows."
    chapter = _parse_chapters(markdown)[0]
    updated = _apply_markdown_revision(
        markdown,
        {
            "action": "insert_after",
            "chapter_id": chapter["id"],
            "heading": "Formula source",
            "content": "Three matrix multiplications contribute the factor six.",
            "anchor": "MLP FLOPs approximately:\n\n\\[\n\\text{flops}_{MLP} \\approx 6BTDF\n\\]",
        },
        "<!-- clideck:revision:test-multiblock-insert -->",
    )

    formula_index = updated.index(r"\text{flops}_{MLP}")
    inserted_index = updated.index("Formula source")
    following_index = updated.index("Memory traffic follows.")
    assert formula_index < inserted_index < following_index


def test_revision_content_normalizes_double_escaped_markdown_linebreaks() -> None:
    markdown = "## Core idea\n\nAn existing note."
    chapter = _parse_chapters(markdown)[0]
    updated = _apply_markdown_revision(
        markdown,
        {
            "action": "insert_after",
            "chapter_id": chapter["id"],
            "heading": "Formula",
            "content": r"The projection is:\n\[\nK = W_K h\n\]\nThis reconstructs the key.",
            "anchor": "An existing note.",
        },
        "<!-- clideck:revision:test-content-linebreaks -->",
    )

    assert r"\n" not in updated
    assert "The projection is:\n\\[\nK = W_K h\n\\]\nThis reconstructs the key." in updated


def test_insert_after_revision_can_use_an_image_markdown_line_as_anchor() -> None:
    markdown = "## Core idea\n\n![Architecture sketch](/static/screenshots/screenshot_000_000150.jpg)\n\nThe decoder reconstructs x."
    chapter = _parse_chapters(markdown)[0]
    updated = _apply_markdown_revision(
        markdown,
        {
            "action": "insert_after",
            "chapter_id": chapter["id"],
            "heading": "图中要点",
            "content": "这张图展示了编码器到解码器的数据流。",
            "anchor": "![Architecture sketch](/static/screenshots/screenshot_000_000150.jpg)",
        },
        "<!-- clideck:revision:test-image-insert -->",
    )

    image_index = updated.index("![Architecture sketch]")
    inserted_index = updated.index("图中要点")
    decoder_index = updated.index("The decoder reconstructs x.")
    assert image_index < inserted_index < decoder_index
    assert "![Architecture sketch](/static/screenshots/screenshot_000_000150.jpg)" in updated


def test_insert_after_revision_can_match_an_image_by_url_or_alt_text() -> None:
    markdown = "## Core idea\n\n![Architecture sketch](/static/screenshots/screenshot_000_000150.jpg)\n\nThe decoder reconstructs x."
    chapter = _parse_chapters(markdown)[0]
    by_url = _apply_markdown_revision(
        markdown,
        {
            "action": "insert_after",
            "chapter_id": chapter["id"],
            "heading": "URL anchor",
            "content": "按图理解。",
            "anchor": "/static/screenshots/screenshot_000_000150.jpg",
        },
        "<!-- clideck:revision:test-image-url -->",
    )
    by_alt = _apply_markdown_revision(
        markdown,
        {
            "action": "insert_after",
            "chapter_id": chapter["id"],
            "heading": "Alt anchor",
            "content": "按图理解。",
            "anchor": "Architecture sketch",
        },
        "<!-- clideck:revision:test-image-alt -->",
    )

    assert by_url.index("URL anchor") < by_url.index("The decoder reconstructs x.")
    assert by_alt.index("Alt anchor") < by_alt.index("The decoder reconstructs x.")


def test_replace_revision_rewrites_only_the_anchored_block() -> None:
    markdown = "## Core idea\n\nThe encoder maps x to z.\n\nThe decoder reconstructs x.\n\n## Next idea\n\nAnother section."
    chapter = _parse_chapters(markdown)[0]
    updated = _apply_markdown_revision(
        markdown,
        {
            "action": "replace",
            "chapter_id": chapter["id"],
            "heading": "Unused heading",
            "content": "The encoder maps x to a latent representation z before decoding.",
            "anchor": "The encoder maps x to z.",
        },
        "<!-- clideck:revision:test-replace -->",
    )

    assert "The encoder maps x to z." not in updated
    assert "The encoder maps x to a latent representation z before decoding." in updated
    assert updated.count("The decoder reconstructs x.") == 1
    assert updated.index("## Next idea") > updated.index("The decoder reconstructs x.")


def test_replace_revision_normalizes_literal_newlines_in_a_multiblock_anchor() -> None:
    original = (
        "DeepSeek MLA compresses the KV cache.\n\n"
        "The activation is projected to a latent vector.\n\n"
        "DeepSeek V2 reduces the cached dimension.\n\n"
        "MLA improves memory-bound decoding."
    )
    markdown = f"## KV cache\n\n### MLA\n\n{original}\n\n### CLA\n\nLayers share KV states."
    chapter = _parse_chapters(markdown)[0]
    model_anchor = original.replace("\n\nDeepSeek V2", r"\nDeepSeek V2").replace("\n\nMLA", r"\nMLA")
    updated = _apply_markdown_revision(
        markdown,
        {
            "action": "replace",
            "chapter_id": chapter["id"],
            "heading": "MLA",
            "content": "MLA caches a compact latent state and reconstructs K/V when needed.",
            "anchor": model_anchor,
        },
        "<!-- clideck:revision:test-mla-replace -->",
    )

    assert original not in updated
    assert updated.index("test-mla-replace") < updated.index("### CLA")
    assert updated.count("MLA caches a compact latent state") == 1


def test_unmatched_rewrite_anchor_does_not_silently_append_to_the_chapter() -> None:
    markdown = "## Core idea\n\nA short note."
    chapter = _parse_chapters(markdown)[0]

    with pytest.raises(VideoLearningError, match="定位"):
        _apply_markdown_revision(
            markdown,
            {
                "action": "replace",
                "chapter_id": chapter["id"],
                "heading": "Rewrite",
                "content": "A richer note.",
                "anchor": "This text is not present.",
            },
            "<!-- clideck:revision:test-missing-anchor -->",
        )


def test_revision_without_an_anchor_falls_back_to_append() -> None:
    markdown = "## Core idea\n\nA short note."
    chapter = _parse_chapters(markdown)[0]
    # The service-level validator downgrades an unanchored rewrite request;
    # this mirrors what happens when a model cannot quote the source exactly.
    from agent_console.video_learning import _validated_revision

    revision = _validated_revision(
        {"action": "replace", "chapter_id": chapter["id"], "content": "A richer note."},
        [chapter],
        chapter,
        source_message_id="message-1",
        at_seconds=0,
        version_id="version-1",
    )
    assert revision is not None
    assert revision["action"] == "append"
    assert revision["anchor"] == ""
