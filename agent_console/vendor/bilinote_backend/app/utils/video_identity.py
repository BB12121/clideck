"""Stable cache identities for downloaded video sources.

The Bilibili BV id identifies an anthology, not necessarily one concrete
part.  Keep the selected ``p`` value in the cache identity so resources from
different parts can never be reused accidentally.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app.utils.url_parser import extract_video_id


_BVID_RE = re.compile(r"BV[0-9A-Za-z]+", re.IGNORECASE)


def video_cache_key(video_url: str, platform: str) -> str:
    """Return a filesystem-safe identity for one concrete video source.

    Bilibili keeps the collection BV id while exposing the selected part as
    ``p``.  Other platforms use their extracted id; local files additionally
    include size and mtime so replacing a file does not reuse stale media.
    """

    raw_url = str(video_url or "").strip()
    normalized_platform = str(platform or "").strip().lower() or "unknown"

    if normalized_platform == "bilibili":
        bvid = extract_video_id(raw_url, "bilibili") or ""
        if not bvid:
            match = _BVID_RE.search(raw_url)
            bvid = match.group(0) if match else ""
        if bvid:
            query = parse_qs(urlparse(raw_url).query)
            part = _positive_int((query.get("p") or query.get("page") or [""])[-1]) or 1
            # A Bilibili URL without ``p`` denotes the first part.  Canonical
            # ``_p1`` keeps it identical to the explicit ``?p=1`` URL.
            return f"{bvid}_p{part}"

    if normalized_platform == "local":
        path = Path(raw_url).expanduser()
        try:
            stat = path.stat()
            source = f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}"
        except OSError:
            source = str(path.resolve())
        return "local-" + hashlib.sha1(source.encode("utf-8")).hexdigest()[:20]

    source_id = extract_video_id(raw_url, normalized_platform) or raw_url
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", str(source_id)).strip("-")
    if safe:
        return safe[:120]
    return "source-" + hashlib.sha1(raw_url.encode("utf-8")).hexdigest()[:20]


def _positive_int(value: str) -> int | None:
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None
