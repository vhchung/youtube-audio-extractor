"""Quản lý nguồn video/audio cục bộ: kiểm tra định dạng, đọc metadata và stream."""

from __future__ import annotations

import mimetypes
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import media
from .common import SUPPORTED_MEDIA_EXTENSIONS

_MIME_OVERRIDES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".m4a": "audio/mp4",
    ".aac": "audio/aac",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".opus": "audio/opus",
    ".wma": "audio/x-ms-wma",
}


class LocalSourceNotFound(KeyError):
    pass


@dataclass
class LocalSource:
    id: str
    path: Path
    media_type: str
    media_kind: str
    duration: float | None
    is_temp_upload: bool = False


class LocalSourceRegistry:
    _MAX_ENTRIES = 30

    def __init__(self) -> None:
        self._items: dict[str, LocalSource] = {}
        self._lock = threading.Lock()

    def register_path(self, raw_path: str | Path, *, is_temp_upload: bool = False) -> dict:
        path = Path(raw_path).expanduser()
        if not path.is_file():
            raise ValueError(f"Không tìm thấy file: {path}")

        ext = path.suffix.lower()
        if ext not in SUPPORTED_MEDIA_EXTENSIONS:
            raise ValueError(
                f"Định dạng file không hỗ trợ ({ext or 'không có đuôi'}). "
                "Hỗ trợ video (MP4, MKV, MOV, AVI, WebM...) và audio (MP3, WAV, M4A, FLAC, OGG...)."
            )

        info = media.probe_media(path)
        size_bytes = path.stat().st_size
        guessed, _ = mimetypes.guess_type(path.name)
        mime = _MIME_OVERRIDES.get(ext) or guessed or "application/octet-stream"

        source_id = uuid.uuid4().hex[:16]
        entry = LocalSource(
            id=source_id,
            path=path,
            media_type=mime,
            media_kind=info["media_kind"],
            duration=info["duration"],
            is_temp_upload=is_temp_upload,
        )

        evicted: LocalSource | None = None
        with self._lock:
            if len(self._items) >= self._MAX_ENTRIES:
                oldest_id = next(iter(self._items))
                evicted = self._items.pop(oldest_id, None)
            self._items[source_id] = entry

        if evicted and evicted.is_temp_upload:
            evicted.path.unlink(missing_ok=True)

        return {
            "id": source_id,
            "source_type": "local",
            "media_kind": entry.media_kind,
            "title": path.stem or path.name,
            "filename": path.name,
            "duration": entry.duration,
            "size_bytes": size_bytes,
            "thumbnail": "",
            "uploader": f"File cục bộ · {ext.lstrip('.').upper()}",
            "is_live": False,
            "stream_url": f"/api/local/stream/{source_id}",
        }

    def get(self, source_id: str) -> LocalSource:
        with self._lock:
            item = self._items.get(source_id)
        if not item:
            raise LocalSourceNotFound(source_id)
        if not item.path.is_file():
            raise LocalSourceNotFound(source_id)
        return item
