"""
In-memory job store for Blueprint Vision web UI.

All data models are immutable (frozen dataclasses). State updates
create new objects and replace them in the store dict.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from enum import Enum
from typing import Dict, List, Optional, Tuple


class FileStatus(str, Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"
    ERROR = "error"


@dataclass(frozen=True)
class CalloutData:
    number: str
    value: int
    full_text: str
    bbox: Tuple[int, int, int, int]
    source: str = "vlm+ocr"
    user_text: Optional[str] = None
    status: str = "pending"  # pending | approved | flagged
    # FAI (First Article Inspection) fields
    cc_sc: str = ""          # "CC" or "SC" or ""
    nominal: str = ""        # Parsed nominal value
    tol_plus: str = ""       # Upper tolerance
    tol_minus: str = ""      # Lower tolerance
    description: str = ""    # Dimension description
    machine: str = ""        # Measurement equipment
    fixture: str = ""        # Fixture


@dataclass(frozen=True)
class PageData:
    page_index: int
    label: str
    width: int
    height: int
    callouts: Tuple[CalloutData, ...] = ()
    status: FileStatus = FileStatus.PENDING


@dataclass(frozen=True)
class FileData:
    file_id: str
    original_name: str
    temp_path: str
    pages: Tuple[PageData, ...] = ()
    status: FileStatus = FileStatus.PENDING


@dataclass(frozen=True)
class JobData:
    job_id: str
    files: Tuple[FileData, ...] = ()
    created_at: str = ""
    status: str = "pending"  # pending | processing | completed


class JobStore:
    """Thread-safe in-memory job store.

    All public methods return new immutable objects. The store itself
    is a simple dict; thread safety relies on the GIL for atomic
    dict operations and the single-threaded processing model.
    """

    def __init__(self) -> None:
        self._jobs: Dict[str, JobData] = {}
        # Raw images stored separately (not serializable).
        # job_id -> file_id -> list of page images (numpy arrays)
        self._images: Dict[str, Dict[str, list]] = {}
        # Annotated images: job_id -> file_id -> list of annotated page images
        self._annotated: Dict[str, Dict[str, list]] = {}

    def create_job(self, files: List[Tuple[str, str]]) -> str:
        """Create a new job with the given files.

        Args:
            files: List of (original_name, temp_path) tuples.

        Returns:
            The new job_id.
        """
        job_id = uuid.uuid4().hex[:12]
        file_entries = tuple(
            FileData(
                file_id=uuid.uuid4().hex[:8],
                original_name=name,
                temp_path=path,
            )
            for name, path in files
        )
        job = JobData(
            job_id=job_id,
            files=file_entries,
            created_at=datetime.now(timezone.utc).isoformat(),
            status="pending",
        )
        self._jobs[job_id] = job
        self._images[job_id] = {}
        self._annotated[job_id] = {}
        return job_id

    def get_job(self, job_id: str) -> Optional[JobData]:
        return self._jobs.get(job_id)

    def update_job_status(self, job_id: str, status: str) -> None:
        job = self._jobs.get(job_id)
        if job is not None:
            self._jobs[job_id] = replace(job, status=status)

    def update_file_status(
        self, job_id: str, file_id: str, status: FileStatus
    ) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        new_files = tuple(
            replace(f, status=status) if f.file_id == file_id else f
            for f in job.files
        )
        self._jobs[job_id] = replace(job, files=new_files)

    def set_file_pages(
        self, job_id: str, file_id: str, pages: List[PageData]
    ) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return
        new_files = tuple(
            replace(f, pages=tuple(pages)) if f.file_id == file_id else f
            for f in job.files
        )
        self._jobs[job_id] = replace(job, files=new_files)

    def set_page_callouts(
        self,
        job_id: str,
        file_id: str,
        page_index: int,
        callouts: List[CalloutData],
        page_status: FileStatus = FileStatus.COMPLETED,
    ) -> None:
        job = self._jobs.get(job_id)
        if job is None:
            return

        def _update_file(f: FileData) -> FileData:
            if f.file_id != file_id:
                return f
            new_pages = tuple(
                replace(p, callouts=tuple(callouts), status=page_status)
                if p.page_index == page_index
                else p
                for p in f.pages
            )
            return replace(f, pages=new_pages)

        new_files = tuple(_update_file(f) for f in job.files)
        self._jobs[job_id] = replace(job, files=new_files)

    def update_callout(
        self,
        job_id: str,
        file_id: str,
        page_index: int,
        callout_index: int,
        text: Optional[str] = None,
        status: Optional[str] = None,
        **fai_fields,
    ) -> Optional[CalloutData]:
        job = self._jobs.get(job_id)
        if job is None:
            return None

        _FAI_KEYS = {
            "cc_sc", "nominal", "tol_plus", "tol_minus",
            "description", "machine", "fixture",
        }

        for f in job.files:
            if f.file_id != file_id:
                continue
            for p in f.pages:
                if p.page_index != page_index:
                    continue
                if callout_index < 0 or callout_index >= len(p.callouts):
                    return None
                old = p.callouts[callout_index]
                updates: Dict = {}
                if text is not None:
                    updates["user_text"] = text
                if status is not None:
                    updates["status"] = status
                for key, val in fai_fields.items():
                    if key in _FAI_KEYS:
                        updates[key] = val
                new_callout = replace(old, **updates)
                new_callouts = list(p.callouts)
                new_callouts[callout_index] = new_callout
                self.set_page_callouts(
                    job_id, file_id, page_index, new_callouts, p.status
                )
                return new_callout
        return None

    def store_images(
        self, job_id: str, file_id: str, images: list
    ) -> None:
        if job_id not in self._images:
            self._images[job_id] = {}
        self._images[job_id][file_id] = images

    def store_annotated(
        self, job_id: str, file_id: str, page_index: int, image
    ) -> None:
        if job_id not in self._annotated:
            self._annotated[job_id] = {}
        if file_id not in self._annotated[job_id]:
            self._annotated[job_id][file_id] = []
        ann_list = self._annotated[job_id][file_id]
        while len(ann_list) <= page_index:
            ann_list.append(None)
        ann_list[page_index] = image

    def get_image(self, job_id: str, file_id: str, page: int):
        """Get original image (numpy array) or None."""
        imgs = self._images.get(job_id, {}).get(file_id, [])
        if 0 <= page < len(imgs):
            return imgs[page]
        return None

    def get_annotated(self, job_id: str, file_id: str, page: int):
        """Get annotated image (numpy array) or None."""
        imgs = self._annotated.get(job_id, {}).get(file_id, [])
        if 0 <= page < len(imgs):
            return imgs[page]
        return None

    def to_dict(self, job: JobData) -> dict:
        """Serialize a JobData to a JSON-compatible dict."""
        return {
            "job_id": job.job_id,
            "status": job.status,
            "created_at": job.created_at,
            "files": [
                {
                    "file_id": f.file_id,
                    "original_name": f.original_name,
                    "status": f.status.value,
                    "pages": [
                        {
                            "page_index": p.page_index,
                            "label": p.label,
                            "width": p.width,
                            "height": p.height,
                            "status": p.status.value,
                            "callouts": [
                                {
                                    "number": c.number,
                                    "value": c.value,
                                    "full_text": c.full_text,
                                    "bbox": list(c.bbox),
                                    "source": c.source,
                                    "user_text": c.user_text,
                                    "status": c.status,
                                    "cc_sc": c.cc_sc,
                                    "nominal": c.nominal,
                                    "tol_plus": c.tol_plus,
                                    "tol_minus": c.tol_minus,
                                    "description": c.description,
                                    "machine": c.machine,
                                    "fixture": c.fixture,
                                }
                                for c in p.callouts
                            ],
                        }
                        for p in f.pages
                    ],
                }
                for f in job.files
            ],
        }
