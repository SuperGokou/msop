"""
File reader module: loads PNG images and converts PDFs to images.
"""
from pathlib import Path
from typing import List, Tuple

import cv2
import numpy as np

from src.config import PDF_DPI, PNG_DIR, PDF_DIR


def load_png(file_path: Path) -> np.ndarray:
    """
    Read a PNG file and return a BGR numpy array.
    Uses numpy.fromfile + cv2.imdecode to handle non-ASCII file paths
    on Windows (cv2.imread cannot read Chinese filenames).
    """
    raw = np.fromfile(str(file_path), dtype=np.uint8)
    img = cv2.imdecode(raw, cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"Cannot read image: {file_path}")
    return img


def load_pdf(file_path: Path, dpi: int = PDF_DPI) -> List[np.ndarray]:
    """
    Convert a PDF to a list of BGR numpy arrays (one per page).
    Uses pypdfium2 (no external poppler dependency required).
    """
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(file_path))
    result = []
    scale = dpi / 72.0  # PDF base is 72 DPI.
    for page_idx in range(len(pdf)):
        page = pdf[page_idx]
        bitmap = page.render(scale=scale)
        pil_img = bitmap.to_pil()
        rgb = np.array(pil_img.convert("RGB"))
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        result.append(bgr)
    pdf.close()
    return result


def collect_images(
    png_dir: Path = PNG_DIR,
    pdf_dir: Path = PDF_DIR,
) -> List[Tuple[str, np.ndarray]]:
    """
    Scan the data directories and return a list of (label, image) tuples.

    - PNGs are loaded directly.
    - PDFs are converted to images; multi-page PDFs produce multiple entries
      with a page suffix (e.g. "filename_p1").

    Returns an immutable-friendly list (new list, new tuples each time).
    """
    entries: List[Tuple[str, np.ndarray]] = []

    # -- PNGs --
    if png_dir.exists():
        for p in sorted(png_dir.glob("*.png")):
            img = load_png(p)
            entries.append((p.stem, img))

    # -- PDFs --
    if pdf_dir.exists():
        for p in sorted(pdf_dir.glob("*.pdf")):
            pages = load_pdf(p)
            if len(pages) == 1:
                entries.append((p.stem, pages[0]))
            else:
                for idx, page_img in enumerate(pages, start=1):
                    entries.append((f"{p.stem}_p{idx}", page_img))

    return entries
