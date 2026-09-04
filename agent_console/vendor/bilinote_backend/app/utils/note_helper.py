import re


_H2_HEADING_RE = re.compile(r"(?m)^##[ \t]+(?P<title>.+?)[ \t]*$")
_FENCE_LINE_RE = re.compile(
    r"^[ \t]{0,3}(?P<fence>`{3,}|~{3,})(?P<rest>[^\r\n]*)"
)
_CONTENT_MARKER_RE = re.compile(
    r"\s*\*?Content-\[(?:(?:\d+):)?\d{1,2}:\d{2}\]\*?\s*$",
    re.IGNORECASE,
)
_INLINE_LINK_RE = re.compile(r"!?\[([^\]]*)\]\([^)]+\)")
_HTML_TAG_RE = re.compile(r"<[^>]+>")


def normalize_markdown_toc(markdown: str) -> str:
    """Rebuild the level-two heading directory as deterministic Markdown links.

    Note generation asks the model for a directory, but model output may be a
    linked Markdown list, a plain bullet list, or may omit the directory.  The
    stored note should not depend on that choice, so derive the directory from
    the actual ``##`` headings after generation.
    """
    if not markdown or not markdown.strip():
        return markdown

    # Markdown examples may themselves contain lines beginning with ``##``.
    # Mask fenced code blocks while preserving character offsets, so those
    # example headings never become note chapters or terminate the directory.
    headings = list(_H2_HEADING_RE.finditer(_mask_fenced_code_blocks(markdown)))
    content_headings = [
        match for match in headings if _heading_label(match.group("title")) != "目录"
    ]
    if not content_headings:
        return markdown

    seen_slugs: dict[str, int] = {}
    entries = []
    for match in content_headings:
        raw_title = match.group("title").strip()
        label = _heading_label(raw_title)
        if not label:
            continue
        base_slug = _heading_slug(raw_title)
        duplicate_index = seen_slugs.get(base_slug, 0)
        seen_slugs[base_slug] = duplicate_index + 1
        slug = base_slug if duplicate_index == 0 else f"{base_slug}-{duplicate_index}"
        entries.append(f"- [{label}](#{slug})")

    if not entries:
        return markdown

    directory = "## 目录\n\n" + "\n".join(entries)
    directory_heading = next(
        (match for match in headings if _heading_label(match.group("title")) == "目录"),
        None,
    )
    if directory_heading is not None:
        next_heading = next(
            (match for match in headings if match.start() > directory_heading.start()),
            None,
        )
        end = next_heading.start() if next_heading is not None else len(markdown)
        prefix = markdown[:directory_heading.start()].rstrip()
        suffix = markdown[end:].lstrip()
    else:
        insertion = content_headings[0].start()
        prefix = markdown[:insertion].rstrip()
        suffix = markdown[insertion:].lstrip()

    parts = [part for part in (prefix, directory, suffix) if part]
    return "\n\n".join(parts).rstrip() + ("\n" if markdown.endswith("\n") else "")


def _mask_fenced_code_blocks(markdown: str) -> str:
    masked_lines = []
    active_fence: tuple[str, int] | None = None

    for line in markdown.splitlines(keepends=True):
        fence_match = _FENCE_LINE_RE.match(line)
        if active_fence is not None:
            masked_lines.append(re.sub(r"[^\r\n]", " ", line))
            if fence_match is not None:
                fence = fence_match.group("fence")
                fence_char, fence_length = active_fence
                if (
                    fence[0] == fence_char
                    and len(fence) >= fence_length
                    and not fence_match.group("rest").strip()
                ):
                    active_fence = None
            continue

        if fence_match is not None:
            fence = fence_match.group("fence")
            active_fence = (fence[0], len(fence))
            masked_lines.append(re.sub(r"[^\r\n]", " ", line))
        else:
            masked_lines.append(line)

    return "".join(masked_lines)


def _heading_label(raw_title: str) -> str:
    title = _CONTENT_MARKER_RE.sub("", raw_title).strip()
    title = _INLINE_LINK_RE.sub(r"\1", title)
    title = _HTML_TAG_RE.sub("", title)
    title = re.sub(r"[`*_~]", "", title)
    return re.sub(r"\s+", " ", title).strip()


def _heading_slug(raw_title: str) -> str:
    title = _INLINE_LINK_RE.sub(r"\1", raw_title)
    title = _HTML_TAG_RE.sub("", title).lower()
    characters = []
    for character in title:
        if character.isalnum() or character in {"-", "_"}:
            characters.append(character)
        elif character.isspace():
            characters.append(" ")
    slug = re.sub(r"\s+", "-", "".join(characters).strip())
    return slug or "section"

def replace_content_markers(markdown: str, video_id: str, platform: str = 'bilibili') -> str:
    """
    替换 *Content-04:16*、Content-04:16 或 Content-[04:16] 为超链接，跳转到对应平台视频的时间位置
    """
    # 匹配三种形式：*Content-04:16*、Content-04:16、Content-[04:16]
    pattern = r"(?:\*?)Content-(?:\[(\d{2}):(\d{2})\]|(\d{2}):(\d{2}))"

    def replacer(match):
        mm = match.group(1) or match.group(3)
        ss = match.group(2) or match.group(4)
        total_seconds = int(mm) * 60 + int(ss)

        if platform == 'bilibili':
            video_id = video_id.replace("_p", "?p=")
            url = f"https://www.bilibili.com/video/{video_id}&t={total_seconds}"
        elif platform == 'youtube':
            url = f"https://www.youtube.com/watch?v={video_id}&t={total_seconds}s"
        elif platform == 'douyin':
            url = f"https://www.douyin.com/video/{video_id}"
            return f"[原片 @ {mm}:{ss}]({url})"
        else:
            return f"({mm}:{ss})"

        return f"[原片 @ {mm}:{ss}]({url})"

    return re.sub(pattern, replacer, markdown)
