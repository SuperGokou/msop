"""
Engineering Drawing Callout Detector
=====================================
Processes mechanical engineering drawings (PNG / PDF), detects circled-number
callouts with their dimension text, annotates the image with red bounding
boxes, and generates a side-by-side HTML report.

Usage:
    python main.py                  # Process all files in data/
    python main.py --png-only       # Skip PDF files
    python main.py --pdf-only       # Skip PNG files
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from src.config import ANNOTATED_DIR, PDF_DIR, PNG_DIR, REPORTS_DIR
from src.file_reader import collect_images, load_png, load_pdf
from src.local_vlm import detect_callouts as vlm_detect, bbox_pct_to_pixels
from src.detector import CalloutResult
from src.annotator import annotate_image, save_annotated_image
from src.report_generator import (
    generate_index,
    generate_report,
    make_thumbnail_b64,
)


def process_single(label: str, image):
    """
    Process one image through the full pipeline.

    Returns a dict with metadata for the index page.
    """
    from src.config import HAS_GPU
    vlm_name = "MiniCPM-V (local)" if HAS_GPU else "Qwen-VL-Max (cloud)"
    print(f"  [1/3] Running {vlm_name} detection ...")
    h, w = image.shape[:2]
    local_callouts = vlm_detect(image)
    # Convert to CalloutResult for annotator compatibility.
    callouts = [
        CalloutResult(
            number=lc.number,
            value=lc.value,
            full_text=f"{lc.number} {lc.text}".strip(),
            bbox=bbox_pct_to_pixels(lc.bbox_pct, w, h),
            source="local_vlm",
        )
        for lc in local_callouts
    ]
    print(f"         Total: {len(callouts)} callout(s)")

    for c in callouts:
        print(f"         {c.number}  {c.full_text}  [{c.source}]")

    print(f"  [2/3] Annotating image ...")
    annotated = annotate_image(image, callouts)
    ann_path = save_annotated_image(annotated, label)
    print(f"         Saved: {ann_path}")

    print(f"  [3/3] Generating HTML report ...")
    report_path = generate_report(label, annotated, callouts)
    print(f"         Saved: {report_path}")

    thumb_b64 = make_thumbnail_b64(annotated)

    return {
        "label": label,
        "report_path": str(report_path),
        "thumb_b64": thumb_b64,
        "count": len(callouts),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Engineering Drawing Callout Detector",
    )
    parser.add_argument(
        "--png-only", action="store_true",
        help="Only process PNG files (skip PDFs)",
    )
    parser.add_argument(
        "--pdf-only", action="store_true",
        help="Only process PDF files (skip PNGs)",
    )
    args = parser.parse_args()

    # Determine which directories to scan.
    png_dir = PNG_DIR if not args.pdf_only else Path("/nonexistent")
    pdf_dir = PDF_DIR if not args.png_only else Path("/nonexistent")

    from src.config import HAS_GPU, LOCAL_VLM_MODEL, QWEN_VLM_MODEL
    from src.local_vlm import check_vlm_availability, check_qwen_availability

    if HAS_GPU:
        vlm_ok = check_vlm_availability()
        vlm_label = f"{LOCAL_VLM_MODEL} (local GPU)"
    else:
        vlm_ok = check_qwen_availability()
        vlm_label = f"{QWEN_VLM_MODEL} (cloud API)"

    print("=" * 60)
    print("  Engineering Drawing Callout Detector")
    print("=" * 60)
    print(f"  PNG dir : {PNG_DIR}")
    print(f"  PDF dir : {PDF_DIR}")
    print(f"  Output  : {ANNOTATED_DIR}")
    print(f"  Reports : {REPORTS_DIR}")
    print(f"  GPU     : {'Yes' if HAS_GPU else 'No'}")
    print(f"  VLM     : {vlm_label} {'[OK]' if vlm_ok else '[NOT AVAILABLE]'}")
    print("=" * 60)

    print("\nCollecting images ...")
    entries = collect_images(png_dir=png_dir, pdf_dir=pdf_dir)

    if not entries:
        print("No images found. Check the data directory.")
        sys.exit(1)

    print(f"Found {len(entries)} image(s) to process.\n")

    index_entries = []
    start = time.time()

    for i, (label, image) in enumerate(entries, start=1):
        print(f"[{i}/{len(entries)}] Processing: {label}")
        result = process_single(label, image)
        index_entries.append(result)
        print()

    # Generate index page.
    index_path = generate_index(index_entries)
    elapsed = time.time() - start

    print("=" * 60)
    print(f"  Done! Processed {len(entries)} drawing(s) in {elapsed:.1f}s")
    print(f"  Index page: {index_path}")
    print("=" * 60)


if __name__ == "__main__":
    main()
