"""
Image annotation module: draws red bounding boxes around detected callouts.
Uses Pillow for Unicode-capable text rendering (OpenCV cannot render CJK/circled numbers).
"""
from pathlib import Path
from typing import List

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from src.config import (
    ANNOTATED_DIR,
    BOX_COLOR_BGR,
    BOX_THICKNESS,
)
from src.detector import CalloutResult

# Label colours in RGB (Pillow uses RGB, not BGR).
_LABEL_COLOR_RGB = (255, 0, 0)
_LABEL_BG_RGB = (255, 255, 255)
_LABEL_FONT_SIZE = 20


def _get_font(size: int = _LABEL_FONT_SIZE) -> ImageFont.FreeTypeFont:
    """
    Return a font that supports Chinese / circled-number glyphs.
    Falls back gracefully to Pillow's default if no system CJK font is found.
    """
    # Common Windows CJK fonts.
    candidates = [
        "C:/Windows/Fonts/msyh.ttc",    # Microsoft YaHei
        "C:/Windows/Fonts/simsun.ttc",   # SimSun
        "C:/Windows/Fonts/simhei.ttf",   # SimHei
        "C:/Windows/Fonts/arial.ttf",    # Fallback
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def annotate_image(
    image: np.ndarray,
    callouts: List[CalloutResult],
) -> np.ndarray:
    """
    Draw red bounding boxes and callout labels on a *copy* of the image.

    Returns a new image (the original is not mutated).
    """
    annotated = image.copy()

    # Draw rectangles with OpenCV (fast).
    for callout in callouts:
        x1, y1, x2, y2 = callout.bbox
        # Skip unpositioned callouts (bbox all zeros) to avoid clutter.
        if x1 == 0 and y1 == 0 and x2 == 0 and y2 == 0:
            continue
        cv2.rectangle(annotated, (x1, y1), (x2, y2), BOX_COLOR_BGR, BOX_THICKNESS)

    # Switch to Pillow for Unicode text labels.
    pil_img = Image.fromarray(cv2.cvtColor(annotated, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(pil_img)
    font = _get_font()

    for callout in callouts:
        x1, y1, x2, y2 = callout.bbox
        # Skip unpositioned callouts.
        if x1 == 0 and y1 == 0 and x2 == 0 and y2 == 0:
            continue
        label = callout.number

        # Measure text size.
        bbox_text = draw.textbbox((0, 0), label, font=font)
        tw = bbox_text[2] - bbox_text[0]
        th = bbox_text[3] - bbox_text[1]

        # Position label above the bounding box.
        label_x = x1
        label_y = max(y1 - th - 8, 0)

        # White background rectangle behind label.
        draw.rectangle(
            [label_x - 2, label_y - 2, label_x + tw + 4, label_y + th + 4],
            fill=_LABEL_BG_RGB,
        )
        draw.text((label_x, label_y), label, fill=_LABEL_COLOR_RGB, font=font)

    # Convert back to OpenCV BGR.
    result = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
    return result


def save_annotated_image(
    annotated: np.ndarray,
    label: str,
    output_dir: Path = ANNOTATED_DIR,
) -> Path:
    """Save the annotated image and return the output path."""
    output_dir.mkdir(parents=True, exist_ok=True)
    safe_name = label.replace(" ", "_").replace("/", "_")
    out_path = output_dir / f"{safe_name}.png"
    # Use cv2.imencode + file write to handle non-ASCII paths on Windows.
    success, buf = cv2.imencode(".png", annotated)
    if success:
        out_path.write_bytes(buf.tobytes())
    return out_path
