"""Tìm ffmpeg, đọc metadata media và chuyển đổi sang wav/mp3/aac."""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from .common import CREATE_NO_WINDOW, JobCancelled, MediaError

log = logging.getLogger("ytaudio.media")

_ffmpeg_cache: str | None = None

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_STREAM_AUDIO_RE = re.compile(r"^\s*Stream\s+#\d+:\d+.*:\s*Audio:", re.MULTILINE)
_STREAM_VIDEO_RE = re.compile(r"^\s*Stream\s+#\d+:\d+.*:\s*Video:([^\r\n]*)", re.MULTILINE)
_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")


def _hms_to_seconds(h: str, m: str, s: str) -> float:
    return int(h) * 3600 + int(m) * 60 + float(s)


def find_ffmpeg() -> str:
    """Dò ffmpeg theo thứ tự: FFMPEG_PATH -> PATH hệ thống -> imageio-ffmpeg."""
    global _ffmpeg_cache
    if _ffmpeg_cache:
        return _ffmpeg_cache

    env_path = os.environ.get("FFMPEG_PATH")
    if env_path and Path(env_path).is_file():
        _ffmpeg_cache = env_path
        return env_path

    which = shutil.which("ffmpeg")
    if which:
        _ffmpeg_cache = which
        return which

    try:
        import imageio_ffmpeg

        bundled = imageio_ffmpeg.get_ffmpeg_exe()
        if bundled and Path(bundled).is_file():
            _ffmpeg_cache = bundled
            return bundled
    except Exception as exc:  # noqa: BLE001
        log.warning("imageio-ffmpeg không dùng được: %s", exc)

    raise MediaError(
        "Không tìm thấy ffmpeg. Cài ffmpeg vào PATH hoặc đặt biến FFMPEG_PATH."
    )


def _fallback_probe_duration(ffmpeg: str, input_path: Path) -> float | None:
    """Đo thời lượng bằng cách đọc nhanh qua stream audio nếu header báo Duration: N/A."""
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(input_path),
                "-vn",
                "-c:a",
                "copy",
                "-f",
                "null",
                "-",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception:  # noqa: BLE001
        return None
    matches = _TIME_RE.findall(proc.stderr or "")
    if not matches:
        return None
    h, m, s = matches[-1]
    val = _hms_to_seconds(h, m, s)
    return val if val > 0 else None


def probe_media(input_path: Path) -> dict:
    """Đọc thời lượng và loại media (video | audio) của file cục bộ bằng ffmpeg."""
    if not input_path.is_file():
        raise MediaError(f"Không tìm thấy file: {input_path}")

    ffmpeg = find_ffmpeg()
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-i", str(input_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            creationflags=CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise MediaError("Đọc thông tin file quá thời gian chờ") from exc

    stderr = proc.stderr or ""
    if not _STREAM_AUDIO_RE.search(stderr):
        raise MediaError("File không có kênh âm thanh để trích xuất.")

    duration: float | None = None
    if m := _DURATION_RE.search(stderr):
        val = _hms_to_seconds(m.group(1), m.group(2), m.group(3))
        if val > 0:
            duration = round(val, 2)
    if duration is None:
        fallback = _fallback_probe_duration(ffmpeg, input_path)
        if fallback is not None:
            duration = round(fallback, 2)

    has_real_video = any(
        "(attached pic)" not in line.lower() for line in _STREAM_VIDEO_RE.findall(stderr)
    )
    return {
        "duration": duration,
        "media_kind": "video" if has_real_video else "audio",
    }


def convert(
    input_path: Path,
    output_path: Path,
    fmt: str,
    quality: str,
    *,
    start: float | None = None,
    end: float | None = None,
    register_proc: Callable[[subprocess.Popen], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> Path:
    """Encode file audio/video đầu vào thành wav/mp3/aac theo chất lượng chọn."""
    ffmpeg = find_ffmpeg()
    args = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error"]
    clip_seconds: float | None = None
    if start is not None and end is not None:
        clip_seconds = max(0.0, end - start)
        if start > 0:
            args += ["-ss", f"{start:.3f}"]
    args += ["-i", str(input_path)]
    if clip_seconds is not None and clip_seconds > 0:
        args += ["-t", f"{clip_seconds:.3f}"]

    if fmt == "wav":
        args += ["-vn", "-c:a", "pcm_s16le", "-ar", quality]
    elif fmt == "mp3":
        args += ["-vn", "-c:a", "libmp3lame", "-b:a", f"{quality}k"]
    elif fmt == "aac":
        args += ["-vn", "-c:a", "aac", "-b:a", f"{quality}k"]
    else:
        raise MediaError(f"Định dạng không hỗ trợ: {fmt}")

    use_progress = on_progress is not None and clip_seconds is not None and clip_seconds > 0
    if use_progress:
        args += ["-progress", "pipe:1", "-nostats"]

    args.append(str(output_path))

    proc = subprocess.Popen(
        args,
        stdout=subprocess.PIPE if use_progress else subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        creationflags=CREATE_NO_WINDOW,
    )
    if register_proc:
        register_proc(proc)

    if use_progress and proc.stdout is not None:
        assert on_progress is not None and clip_seconds is not None
        for raw_line in proc.stdout:
            if should_cancel and should_cancel():
                proc.kill()
                break
            line = raw_line.decode("utf-8", "replace").strip()
            if line.startswith("out_time_us="):
                try:
                    us = int(line.split("=", 1)[1])
                    on_progress(min(max(us / 1_000_000.0 / clip_seconds, 0.0), 1.0))
                except ValueError:
                    pass
            elif line == "progress=end":
                on_progress(1.0)
        _, stderr = proc.communicate()
    else:
        _, stderr = proc.communicate()

    if should_cancel and should_cancel():
        output_path.unlink(missing_ok=True)
        raise JobCancelled()
    if proc.returncode != 0:
        detail = (stderr or b"").decode("utf-8", "replace").strip()[-400:]
        raise MediaError(f"ffmpeg lỗi (code {proc.returncode}): {detail}")
    if not output_path.is_file() or output_path.stat().st_size == 0:
        raise MediaError("ffmpeg không tạo được file đầu ra")
    return output_path
