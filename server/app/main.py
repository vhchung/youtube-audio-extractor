"""FastAPI sidecar: metadata, extract job, tiến trình và tải file kết quả."""

from __future__ import annotations

import logging
import tempfile
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.responses import FileResponse

from .common import SUPPORTED_MEDIA_EXTENSIONS, LiveVideoError, MediaError
from .jobs import JobManager, JobNotFound
from .local import LocalSourceNotFound, LocalSourceRegistry
from .voice import demucs_available
from .yt import get_metadata, is_valid_youtube_url

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
log = logging.getLogger("ytaudio")

app = FastAPI(title="YouTube Audio Extract sidecar", version="1.0.2")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # chỉ bind 127.0.0.1, dùng nội bộ
    allow_methods=["*"],
    allow_headers=["*"],
)

manager = JobManager()
local_sources = LocalSourceRegistry()


class LocalProbeRequest(BaseModel):
    path: str


class ExtractRequest(BaseModel):
    url: str | None = None
    local_id: str | None = None
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    format: str = "mp3"
    quality: str = "192"
    voice_only: bool = False
    title: str = ""


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "voice_available": demucs_available()}


@app.get("/api/metadata")
def metadata(url: str = Query(...)) -> dict:
    if not is_valid_youtube_url(url):
        raise HTTPException(status_code=400, detail="URL YouTube không hợp lệ")
    try:
        return get_metadata(url)
    except LiveVideoError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/local/probe")
def local_probe(req: LocalProbeRequest) -> dict:
    try:
        return local_sources.register_path(req.path)
    except (ValueError, MediaError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/local/upload")
async def local_upload(request: Request, filename: str = Query(...)) -> dict:
    """Fallback cho trình duyệt thường (không có Tauri IPC) tải file lên sidecar."""
    safe_name = Path(filename).name
    ext = Path(safe_name).suffix.lower()
    if ext not in SUPPORTED_MEDIA_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Định dạng file không hỗ trợ ({ext or 'không có đuôi'}).",
        )

    upload_dir = Path(tempfile.gettempdir()) / "ytae_uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    target = upload_dir / f"{uuid.uuid4().hex[:12]}_{safe_name}"

    try:
        with target.open("wb") as fh:
            async for chunk in request.stream():
                fh.write(chunk)
        return local_sources.register_path(target, is_temp_upload=True)
    except (ValueError, MediaError) as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        target.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Không đọc được file tải lên: {exc}") from exc


@app.get("/api/local/stream/{source_id}")
def local_stream(source_id: str) -> FileResponse:
    try:
        src = local_sources.get(source_id)
    except LocalSourceNotFound as exc:
        raise HTTPException(status_code=404, detail="Không tìm thấy nguồn media cục bộ") from exc
    return FileResponse(path=src.path, media_type=src.media_type)


@app.post("/api/extract")
def extract(req: ExtractRequest) -> dict:
    if req.local_id:
        try:
            src = local_sources.get(req.local_id)
        except LocalSourceNotFound as exc:
            raise HTTPException(status_code=404, detail="Không tìm thấy file cục bộ đã chọn") from exc
        try:
            job = manager.create(
                local_path=src.path,
                source_type="local",
                start=req.start,
                end=req.end,
                fmt=req.format,
                quality=req.quality,
                voice_only=req.voice_only,
                title=req.title or src.path.stem or "local_audio",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"job_id": job.id}

    if not req.url or not is_valid_youtube_url(req.url):
        raise HTTPException(status_code=400, detail="URL YouTube không hợp lệ")
    try:
        job = manager.create(
            url=req.url,
            source_type="youtube",
            start=req.start,
            end=req.end,
            fmt=req.format,
            quality=req.quality,
            voice_only=req.voice_only,
            title=req.title or "youtube_audio",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"job_id": job.id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str) -> dict:
    try:
        return manager.get(job_id).snapshot()
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail="Không tìm thấy job") from exc


@app.post("/api/jobs/{job_id}/cancel")
def job_cancel(job_id: str) -> dict:
    try:
        return manager.cancel(job_id).snapshot()
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail="Không tìm thấy job") from exc


@app.get("/api/jobs/{job_id}/file")
def job_file(job_id: str) -> FileResponse:
    """Dùng cho chế độ chạy trong trình duyệt (không có Tauri IPC)."""
    try:
        job = manager.get(job_id)
    except JobNotFound as exc:
        raise HTTPException(status_code=404, detail="Không tìm thấy job") from exc
    if job.status != "done" or not job.output_path:
        raise HTTPException(status_code=409, detail="Job chưa hoàn tất")
    return FileResponse(path=job.output_path, filename=job.output_name)
