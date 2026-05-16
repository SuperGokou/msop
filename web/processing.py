"""
Async processing wrapper: runs the detection pipeline
in a background thread and emits SSE-compatible progress events.

Pipeline routing (optimized two-phase hybrid):
  Vector PDFs  -> pdfplumber extraction -> DeepSeek text batch -> FAI
  Raster/Image -> MiniCPM-V detection   -> DeepSeek text batch -> FAI
  Fast mode    -> MiniCPM-V detection   -> dim_parser fallback -> 3 cols
"""
from __future__ import annotations

import json
import queue
import traceback
from pathlib import Path
from typing import List, Optional

import numpy as np

from src.annotator import annotate_image
from src.api_client import DeepSeekError, parse_callouts_batch
from src.config import CORRECTIONS_MAX_EXAMPLES
from src.detector import CalloutResult
from src.file_reader import load_pdf, load_png
from src.local_vlm import (
    LocalCallout,
    bbox_pct_to_pixels,
    check_vlm_availability,
    detect_callouts as vlm_detect_callouts,
)
from web.correction_store import CorrectionStore
from web.dim_parser import parse_dimension
from web.jobs import (
    CalloutData,
    FileStatus,
    JobStore,
    PageData,
)
from web.text_utils import normalize_dim_text


# _normalize_dim_text is now imported from web.text_utils
# (aliased as normalize_dim_text at import time)
_normalize_dim_text = normalize_dim_text


def _emit(event_queue: queue.Queue, event: dict) -> None:
    """Put a JSON event into the SSE queue."""
    event_queue.put(json.dumps(event, ensure_ascii=False))


def _load_file(path: str) -> List[np.ndarray]:
    """Load a file as a list of images (one per page)."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".png" or ext in (".jpg", ".jpeg", ".bmp", ".tiff", ".tif"):
        return [load_png(p)]
    elif ext == ".pdf":
        return load_pdf(p)
    else:
        raise ValueError(f"Unsupported file type: {ext}")


# -----------------------------------------------------------------------
# Step 1: Raw callout extraction (local, fast)
# -----------------------------------------------------------------------

def _try_vector_extraction(
    file_path: str, images: List[np.ndarray]
) -> Optional[List[List[dict]]]:
    """Extract callouts from vector PDF via pdfplumber.

    Returns list of callout-dict lists (one per page), or None if not
    a vector PDF or extraction finds nothing.  Each dict has keys:
    number (int), text (str), display (str), bbox (pixel tuple), source.
    """
    p = Path(file_path)
    if p.suffix.lower() != ".pdf":
        return None

    from src.vector_extractor import (
        is_vector_pdf,
        extract_callouts_from_vector_pdf,
        vector_callouts_to_pixel_coords,
    )

    if not is_vector_pdf(p):
        return None

    print("         Vector PDF detected, using spatial anchor pipeline ...")

    try:
        page_results = extract_callouts_from_vector_pdf(p)
    except Exception as exc:
        print(f"         Vector extraction failed: {exc}")
        return None

    import pdfplumber

    all_page_callouts: List[List[dict]] = []
    total_found = 0

    with pdfplumber.open(str(p)) as pdf:
        for page_idx, (_, callouts) in enumerate(page_results):
            if page_idx >= len(images):
                break

            img = images[page_idx]
            img_h, img_w = img.shape[:2]
            page = pdf.pages[page_idx]
            page_w = float(page.width)
            page_h = float(page.height)

            pixel_callouts = vector_callouts_to_pixel_coords(
                callouts, page_w, page_h, img_w, img_h
            )

            page_dicts = []
            for cr in pixel_callouts:
                # Strip circled-number prefix from full_text for dim text.
                dim_text = cr.full_text
                if dim_text.startswith(cr.number):
                    dim_text = dim_text[len(cr.number) :].strip()

                page_dicts.append({
                    "number": cr.value,
                    "text": _normalize_dim_text(dim_text),
                    "display": cr.number,
                    "bbox": cr.bbox,
                    "source": "vector",
                })

            all_page_callouts.append(page_dicts)
            total_found += len(page_dicts)

    if total_found == 0:
        print("         Vector extraction found 0 callouts")
        return None

    print(
        f"         Vector extraction: {total_found} callout(s) "
        f"across {len(all_page_callouts)} page(s)"
    )
    return all_page_callouts


def _vlm_detect(image: np.ndarray) -> List[dict]:
    """Run MiniCPM-V detection and return standardized callout dicts."""
    callouts = vlm_detect_callouts(image)
    h, w = image.shape[:2]

    results = []
    for c in callouts:
        bbox = bbox_pct_to_pixels(c.bbox_pct, w, h)
        results.append({
            "number": c.value,
            "text": _normalize_dim_text(c.text),
            "display": c.number,
            "bbox": bbox,
            "source": "local_vlm",
        })
    return results


# -----------------------------------------------------------------------
# Step 2: Enrichment (remote DeepSeek or local dim_parser)
# -----------------------------------------------------------------------

def _enrich_with_deepseek(
    callout_dicts: List[dict],
    corr_store: Optional[CorrectionStore] = None,
) -> List[dict]:
    """Enrich callout dicts with DeepSeek FAI parsing (single batch call).

    If a CorrectionStore is provided, builds a get_corrections callable
    that retrieves similar past corrections as few-shot examples.
    """
    if not callout_dicts:
        return callout_dicts

    # Build correction retrieval callable.
    get_corrections = None
    if corr_store is not None and corr_store.count() > 0:
        def get_corrections(texts: List[str]) -> List[dict]:
            all_corrections: list[dict] = []
            seen_ids: set[int] = set()
            for text in texts:
                for corr in corr_store.find_similar(
                    text, limit=CORRECTIONS_MAX_EXAMPLES
                ):
                    cid = corr.get("id", id(corr))
                    if cid not in seen_ids:
                        all_corrections.append(corr)
                        seen_ids.add(cid)
            return all_corrections[:CORRECTIONS_MAX_EXAMPLES]

    try:
        fai_results = parse_callouts_batch(
            callout_dicts, get_corrections=get_corrections
        )
    except DeepSeekError as e:
        print(f"         DeepSeek failed: {e}, using dim_parser fallback")
        return _enrich_with_dim_parser(callout_dicts)

    enriched = []
    for cd, fai in zip(callout_dicts, fai_results):
        enriched.append({
            **cd,
            "cc_sc": fai.cc_sc,
            "nominal": fai.nominal,
            "tol_plus": fai.tol_plus,
            "tol_minus": fai.tol_minus,
            "description": fai.description,
            "machine": fai.machine,
            "fixture": fai.fixture,
        })
    return enriched


def _enrich_with_dim_parser(callout_dicts: List[dict]) -> List[dict]:
    """Fallback: enrich using local dim_parser (3 columns only)."""
    enriched = []
    for cd in callout_dicts:
        parsed = parse_dimension(cd.get("text", ""))
        enriched.append({
            **cd,
            "cc_sc": "",
            "nominal": parsed.nominal,
            "tol_plus": parsed.tol_plus,
            "tol_minus": parsed.tol_minus,
            "description": "",
            "machine": "",
            "fixture": "",
        })
    return enriched


# -----------------------------------------------------------------------
# Conversion helpers
# -----------------------------------------------------------------------

def _dicts_to_callout_data(callout_dicts: List[dict]) -> List[CalloutData]:
    """Convert enriched callout dicts to CalloutData objects."""
    results = []
    for cd in callout_dicts:
        display = cd.get("display", str(cd.get("number", "")))
        text = cd.get("text", "")
        full_text = f"{display} {text}".strip() if text else display
        results.append(CalloutData(
            number=display,
            value=cd.get("number", 0),
            full_text=full_text,
            bbox=cd.get("bbox", (0, 0, 0, 0)),
            source=cd.get("source", "unknown"),
            user_text=None,
            status="pending",
            cc_sc=cd.get("cc_sc", ""),
            nominal=cd.get("nominal", ""),
            tol_plus=cd.get("tol_plus", ""),
            tol_minus=cd.get("tol_minus", ""),
            description=cd.get("description", ""),
            machine=cd.get("machine", ""),
            fixture=cd.get("fixture", ""),
        ))
    return results


def _dicts_to_callout_results(callout_dicts: List[dict]) -> List[CalloutResult]:
    """Convert callout dicts to CalloutResult for annotation rendering."""
    results = []
    for cd in callout_dicts:
        display = cd.get("display", str(cd.get("number", "")))
        text = cd.get("text", "")
        full_text = f"{display} {text}".strip() if text else display
        results.append(CalloutResult(
            number=display,
            value=cd.get("number", 0),
            full_text=full_text,
            bbox=cd.get("bbox", (0, 0, 0, 0)),
            source=cd.get("source", "unknown"),
        ))
    return results


# -----------------------------------------------------------------------
# Main job processor
# -----------------------------------------------------------------------

def process_job(
    job_id: str,
    store: JobStore,
    event_queue: queue.Queue,
    fast_mode: bool = False,
    corr_store: Optional[CorrectionStore] = None,
) -> None:
    """Process all files in a job. Runs in a background thread.

    Pipeline routing:
      1. Vector PDF -> pdfplumber + DeepSeek batch parse
      2. Raster/Image -> MiniCPM-V + DeepSeek batch parse
      3. fast_mode or DeepSeek failure -> dim_parser fallback
    """
    job = store.get_job(job_id)
    if job is None:
        return

    store.update_job_status(job_id, "processing")
    total_files = len(job.files)

    for file_idx, file_data in enumerate(job.files):
        file_id = file_data.file_id
        file_name = file_data.original_name

        _emit(event_queue, {
            "type": "file_start",
            "file_id": file_id,
            "name": file_name,
            "index": file_idx,
            "total": total_files,
        })

        store.update_file_status(job_id, file_id, FileStatus.PROCESSING)

        try:
            # Load the file into images.
            images = _load_file(file_data.temp_path)
            store.store_images(job_id, file_id, images)

            # Create page metadata.
            stem = Path(file_data.original_name).stem
            pages: List[PageData] = []
            for pi, img in enumerate(images):
                h, w = img.shape[:2]
                label = stem if len(images) == 1 else f"{stem}_p{pi + 1}"
                pages.append(PageData(
                    page_index=pi, label=label, width=w, height=h,
                ))
            store.set_file_pages(job_id, file_id, pages)

            # Try vector extraction first (for PDFs).
            vector_results = None
            if not fast_mode:
                vector_results = _try_vector_extraction(
                    file_data.temp_path, images
                )

            # Process each page.
            for pi, img in enumerate(images):
                _emit(event_queue, {
                    "type": "page_start",
                    "file_id": file_id,
                    "page": pi,
                    "total_pages": len(images),
                })

                # Step 1: Extract raw callouts (local, fast).
                if vector_results is not None and pi < len(vector_results):
                    callout_dicts = vector_results[pi]
                    pipeline = "vector"
                else:
                    callout_dicts = _vlm_detect(img)
                    pipeline = "local_vlm"

                # Step 2: Enrich with DeepSeek or dim_parser.
                if not fast_mode and callout_dicts:
                    callout_dicts = _enrich_with_deepseek(
                        callout_dicts, corr_store=corr_store
                    )
                    pipeline = (
                        "vector+deepseek"
                        if pipeline == "vector"
                        else "local_vlm+deepseek"
                    )
                elif callout_dicts:
                    callout_dicts = _enrich_with_dim_parser(callout_dicts)

                # Convert to data models.
                callout_data = _dicts_to_callout_data(callout_dicts)
                callout_results = _dicts_to_callout_results(callout_dicts)

                # Store callouts.
                store.set_page_callouts(
                    job_id, file_id, pi, callout_data
                )

                # Generate annotated image.
                annotated = annotate_image(img, callout_results)
                store.store_annotated(job_id, file_id, pi, annotated)

                _emit(event_queue, {
                    "type": "page_done",
                    "file_id": file_id,
                    "page": pi,
                    "callout_count": len(callout_data),
                    "pipeline": pipeline,
                })

            store.update_file_status(job_id, file_id, FileStatus.COMPLETED)
            _emit(event_queue, {
                "type": "file_done",
                "file_id": file_id,
                "status": "completed",
            })

        except Exception as exc:
            tb = traceback.format_exc()
            print(f"Error processing {file_name}: {tb}")
            store.update_file_status(job_id, file_id, FileStatus.ERROR)
            _emit(event_queue, {
                "type": "error",
                "file_id": file_id,
                "message": str(exc),
            })

    store.update_job_status(job_id, "completed")
    _emit(event_queue, {
        "type": "job_done",
        "job_id": job_id,
    })
