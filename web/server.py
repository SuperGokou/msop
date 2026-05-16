"""
FastAPI server for the Blueprint Vision web UI.

Serves the static frontend and provides API endpoints for file upload,
batch processing with SSE progress, image serving, callout validation,
and report export.
"""
from __future__ import annotations

import hashlib
import io
import os
import queue
import shutil
import tempfile
import threading
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import Dict, Tuple

import cv2
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    FileResponse,
    JSONResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles

from src.config import CORRECTIONS_DB_PATH
from web.correction_store import CorrectionStore
from web.jobs import JobStore
from web.processing import process_job

# ---------------------------------------------------------------------------
# App setup
# ---------------------------------------------------------------------------

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_STATIC_DIR = _PROJECT_ROOT / "static"
_ALLOWED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".tif"}
_MAX_FILES = 100

app = FastAPI(title="Blueprint Vision", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global state.
store = JobStore()
correction_store = CorrectionStore(CORRECTIONS_DB_PATH)
_event_queues: Dict[str, queue.Queue] = {}
# JPEG encoding cache: (job_id, file_id, page, type) -> bytes
_jpeg_cache: Dict[Tuple[str, str, int, str], bytes] = {}


def _encode_jpeg_cached(
    job_id: str, file_id: str, page: int, img_type: str
) -> bytes | None:
    """Encode image to JPEG with caching."""
    key = (job_id, file_id, page, img_type)
    cached = _jpeg_cache.get(key)
    if cached is not None:
        return cached

    if img_type == "original":
        img = store.get_image(job_id, file_id, page)
    else:
        img = store.get_annotated(job_id, file_id, page)

    if img is None:
        return None

    success, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not success:
        return None

    data = buf.tobytes()
    _jpeg_cache[key] = data
    return data


# ---------------------------------------------------------------------------
# API endpoints
# ---------------------------------------------------------------------------


@app.post("/api/upload")
async def upload_files(
    files: list[UploadFile] = File(...),
    fast_mode: bool = False,
):
    """Upload files and create a processing job.

    Args:
        fast_mode: If true, use OCR-only (skip VLM). Much faster (~5s/file)
                   but may miss some callouts.
    """
    if len(files) > _MAX_FILES:
        raise HTTPException(400, f"Maximum {_MAX_FILES} files allowed")
    if not files:
        raise HTTPException(400, "No files provided")

    # Validate extensions.
    for f in files:
        ext = Path(f.filename or "").suffix.lower()
        if ext not in _ALLOWED_EXTENSIONS:
            raise HTTPException(
                400,
                f"Unsupported file type: {f.filename} ({ext})",
            )

    # Save to temp directory.
    tmp_dir = tempfile.mkdtemp(prefix="bv_")
    file_entries = []
    for f in files:
        name = f.filename or "unknown"
        safe_name = name.replace("/", "_").replace("\\", "_")
        dest = os.path.join(tmp_dir, safe_name)
        with open(dest, "wb") as fp:
            content = await f.read()
            fp.write(content)
        file_entries.append((name, dest))

    # Create job.
    job_id = store.create_job(file_entries)

    # Start processing in background thread.
    eq: queue.Queue = queue.Queue()
    _event_queues[job_id] = eq
    t = threading.Thread(
        target=process_job,
        args=(job_id, store, eq, fast_mode, correction_store),
        daemon=True,
    )
    t.start()

    return {"job_id": job_id, "file_count": len(files), "fast_mode": fast_mode}


@app.get("/api/jobs/{job_id}/stream")
async def job_stream(job_id: str):
    """SSE endpoint for real-time processing progress."""
    job = store.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")

    eq = _event_queues.get(job_id)
    if eq is None:
        raise HTTPException(404, "No event stream for this job")

    def _generate():
        while True:
            try:
                data = eq.get(timeout=30)
                yield f"data: {data}\n\n"
                # Stop streaming after job_done.
                if '"type": "job_done"' in data or '"type":"job_done"' in data:
                    break
            except queue.Empty:
                # Send keepalive comment.
                yield ": keepalive\n\n"

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/jobs/{job_id}")
async def get_job(job_id: str):
    """Get full job state."""
    job = store.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return store.to_dict(job)


@app.get("/api/jobs/{job_id}/files/{file_id}/pages/{page}/image")
async def get_image(job_id: str, file_id: str, page: int):
    """Serve the original page image as JPEG (cached)."""
    data = _encode_jpeg_cached(job_id, file_id, page, "original")
    if data is None:
        raise HTTPException(404, "Image not found")
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.get("/api/jobs/{job_id}/files/{file_id}/pages/{page}/annotated")
async def get_annotated(job_id: str, file_id: str, page: int):
    """Serve the annotated page image as JPEG (cached)."""
    data = _encode_jpeg_cached(job_id, file_id, page, "annotated")
    if data is None:
        raise HTTPException(404, "Annotated image not found")
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.put("/api/jobs/{job_id}/files/{file_id}/pages/{page}/callouts/{index}")
async def update_callout(
    job_id: str, file_id: str, page: int, index: int, body: dict
):
    """Update a callout's text, status, and/or FAI fields."""
    text = body.get("text")
    status = body.get("status")

    if status is not None and status not in ("pending", "approved", "flagged", "deleted"):
        raise HTTPException(400, "Invalid status")

    # Extract FAI field updates.
    fai_fields = {}
    for key in ("cc_sc", "nominal", "tol_plus", "tol_minus",
                "description", "machine", "fixture"):
        if key in body:
            fai_fields[key] = body[key]

    result = store.update_callout(
        job_id, file_id, page, index,
        text=text, status=status, **fai_fields,
    )
    if result is None:
        raise HTTPException(404, "Callout not found")

    # Save approved corrections to the RAG store for future accuracy.
    if status == "approved":
        dim_text = result.user_text or result.full_text
        # Strip the callout number prefix (e.g. "① ") from full_text.
        if dim_text == result.full_text and result.number:
            prefix = result.number + " "
            if dim_text.startswith(prefix):
                dim_text = dim_text[len(prefix):]
        correction_store.save_correction(dim_text, {
            "nominal": result.nominal,
            "tol_plus": result.tol_plus,
            "tol_minus": result.tol_minus,
            "cc_sc": result.cc_sc,
            "description": result.description,
            "machine": result.machine,
            "fixture": result.fixture,
        })

    return {
        "success": True,
        "callout": {
            "number": result.number,
            "value": result.value,
            "full_text": result.full_text,
            "bbox": list(result.bbox),
            "source": result.source,
            "user_text": result.user_text,
            "status": result.status,
            "cc_sc": result.cc_sc,
            "nominal": result.nominal,
            "tol_plus": result.tol_plus,
            "tol_minus": result.tol_minus,
            "description": result.description,
            "machine": result.machine,
            "fixture": result.fixture,
        },
    }


@app.post("/api/jobs/{job_id}/export/csv")
async def export_csv(
    job_id: str,
    approved_only: bool = False,
    file_id: str | None = None,
):
    """Generate CSV matching the PPT table format.

    Args:
        approved_only: If true, only include approved callouts.
        file_id: If provided, only export this file. Otherwise export all.
    """
    import csv

    job = store.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")

    # Filter to selected file if specified.
    files = job.files
    if file_id:
        files = [f for f in files if f.file_id == file_id]
        if not files:
            raise HTTPException(404, "File not found in job")

    # Count stats for logging.
    total = sum(len(p.callouts) for f in files for p in f.pages)
    approved_count = sum(
        1 for f in files for p in f.pages for c in p.callouts
        if c.status == "approved"
    )
    print(
        f"  [CSV Export] file_id={file_id}, approved_only={approved_only}, "
        f"total={total}, approved={approved_count}"
    )

    buf = io.StringIO()
    # Write UTF-8 BOM for Excel compatibility.
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow([
        "序号 Serial No.",
        "尺寸编号 FAI No.",
        "关键质量特性 CC/SC",
        "标称值 Nom",
        "上公差 Tol+",
        "下公差 Tol-",
        "尺寸说明 Description",
        "测量设备 Machine",
        "治具 Fixture",
    ])

    serial = 0
    for f in files:
        for p in f.pages:
            for c in p.callouts:
                if c.status == "deleted":
                    continue
                if approved_only and c.status != "approved":
                    continue
                serial += 1
                writer.writerow([
                    serial,
                    c.value,
                    c.cc_sc,
                    c.nominal,
                    c.tol_plus,
                    c.tol_minus,
                    c.description,
                    c.machine,
                    c.fixture,
                ])

    csv_bytes = buf.getvalue().encode("utf-8")
    export_name = f"callouts_{file_id or job_id}.csv"
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{export_name}"'
        },
    )


@app.post("/api/jobs/{job_id}/export/pptx")
async def export_pptx(
    job_id: str,
    approved_only: bool = False,
    file_id: str | None = None,
):
    """Generate PPTX report and return as download.

    Args:
        approved_only: If true, only include approved callouts.
        file_id: If provided, only export this file. Otherwise export all.
    """
    from web.export_pptx import generate_pptx

    job = store.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")

    # Filter to selected file if specified.
    if file_id:
        filtered_files = [f for f in job.files if f.file_id == file_id]
        if not filtered_files:
            raise HTTPException(404, "File not found in job")
    else:
        filtered_files = None

    files_for_stats = filtered_files or job.files
    total = sum(len(p.callouts) for f in files_for_stats for p in f.pages)
    approved_count = sum(
        1 for f in files_for_stats for p in f.pages for c in p.callouts
        if c.status == "approved"
    )
    print(
        f"  [PPTX Export] file_id={file_id}, approved_only={approved_only}, "
        f"total={total}, approved={approved_count}"
    )

    buf = generate_pptx(
        job, store, approved_only=approved_only, file_ids=[file_id] if file_id else None,
    )
    export_name = f"report_{file_id or job_id}.pptx"
    return StreamingResponse(
        buf,
        media_type=(
            "application/vnd.openxmlformats-officedocument"
            ".presentationml.presentation"
        ),
        headers={
            "Content-Disposition": f'attachment; filename="{export_name}"'
        },
    )


# ---------------------------------------------------------------------------
# Static files (must be last to act as catch-all)
# ---------------------------------------------------------------------------

# Serve index.html at root.
@app.get("/")
async def index():
    return FileResponse(_STATIC_DIR / "index.html")


# Serve other static assets.
if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")
