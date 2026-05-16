"""
Hybrid VLM + OCR callout detector.

VLM (MiniCPM-V via Ollama) identifies WHAT callouts exist (number + text).
PaddleOCR finds WHERE each callout number is in the image (bbox).

This separation plays to each tool's strength:
  - Small VLM is good at understanding content but bad at coordinates
  - PaddleOCR is excellent at text detection with precise positions
"""
from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
import requests

from src.config import (
    HAS_GPU,
    LOCAL_VLM_API_KEY,
    LOCAL_VLM_BASE_URL,
    LOCAL_VLM_MAX_TOKENS,
    LOCAL_VLM_MODEL,
    LOCAL_VLM_PROMPT,
    LOCAL_VLM_TIMEOUT,
    QWEN_VLM_API_KEY,
    QWEN_VLM_BASE_URL,
    QWEN_VLM_MODEL,
    QWEN_VLM_TIMEOUT,
)


@dataclass(frozen=True)
class LocalCallout:
    """A callout detected by VLM + OCR."""

    number: str
    value: int
    text: str
    bbox_pct: Tuple[float, float, float, float]  # (x%, y%, w%, h%)


# ---------------------------------------------------------------------------
# PaddleOCR singleton (lazy init, ~2s first call)
# ---------------------------------------------------------------------------

_ocr_instance = None


def _get_ocr():
    """Get or create the PaddleOCR instance."""
    global _ocr_instance
    if _ocr_instance is None:
        from paddleocr import PaddleOCR
        _ocr_instance = PaddleOCR(use_angle_cls=True, lang="ch", show_log=False)
    return _ocr_instance


def locate_numbers_ocr(
    image: np.ndarray,
    target_values: List[int],
    max_box_size: int = 200,
) -> Dict[int, Tuple[int, int, int, int]]:
    """Use PaddleOCR to find callout number positions in the image.

    Scans all detected text, filters for small standalone digit boxes
    matching the target callout values, and returns pixel bboxes.

    Args:
        image: BGR numpy array.
        target_values: List of callout numbers to locate.
        max_box_size: Maximum width/height (px) for a callout number box.

    Returns:
        Dict mapping callout value -> (x1, y1, x2, y2) pixel bbox.
    """
    if not target_values:
        return {}

    target_set = set(target_values)
    ocr = _get_ocr()

    # Convert BGR to RGB for PaddleOCR.
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    results = ocr.ocr(rgb, cls=False)

    if not results or not results[0]:
        return {}

    found: Dict[int, Tuple[int, int, int, int]] = {}
    found_conf: Dict[int, float] = {}

    for line in results[0]:
        box, (text, conf) = line[0], line[1]
        text = text.strip()

        # Extract digits from text that may contain surrounding artifacts
        # like "(1)", "1.", or circled numerals with OCR noise.
        digit_match = re.search(r'^\D*(\d{1,3})\D*$', text)
        if not digit_match:
            continue

        value = int(digit_match.group(1))

        if value not in target_set:
            continue

        # Compute bounding rect from the 4-point polygon.
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        x1, y1 = int(min(xs)), int(min(ys))
        x2, y2 = int(max(xs)), int(max(ys))
        w, h = x2 - x1, y2 - y1

        # Callout numbers are small, isolated text.
        if w > max_box_size or h > max_box_size:
            continue

        # Keep the highest-confidence match for each value.
        if value not in found or conf > found_conf.get(value, 0.0):
            found[value] = (x1, y1, x2, y2)
            found_conf[value] = conf

    return found


# ---------------------------------------------------------------------------
# Ollama VLM calls
# ---------------------------------------------------------------------------

def _ollama_headers() -> dict:
    """Build HTTP headers for Ollama API (with auth if configured)."""
    headers = {"Content-Type": "application/json"}
    if LOCAL_VLM_API_KEY:
        headers["Authorization"] = f"Bearer {LOCAL_VLM_API_KEY}"
    return headers


def check_vlm_availability() -> bool:
    """Check if the configured VLM model is available in Ollama."""
    try:
        resp = requests.get(
            f"{LOCAL_VLM_BASE_URL}/api/tags",
            headers=_ollama_headers(),
            timeout=5,
        )
        if resp.status_code != 200:
            return False
        models = [m["name"] for m in resp.json().get("models", [])]
        target = LOCAL_VLM_MODEL
        return any(
            m == target or m == f"{target}:latest" or m.startswith(f"{target}:")
            for m in models
        )
    except Exception:
        return False


def _downscale(image: np.ndarray, max_dim: int = 1600) -> np.ndarray:
    """Downscale image so longest side <= max_dim."""
    h, w = image.shape[:2]
    if max(h, w) <= max_dim:
        return image
    scale = max_dim / max(h, w)
    return cv2.resize(
        image, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA
    )


def _encode_image_b64(image: np.ndarray) -> str:
    """Encode image as JPEG base64."""
    _, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return base64.b64encode(buf.tobytes()).decode("ascii")


def _call_ollama(prompt: str, image_b64: str) -> Optional[str]:
    """Send a prompt + image to Ollama and return the text response."""
    try:
        resp = requests.post(
            f"{LOCAL_VLM_BASE_URL}/api/chat",
            headers=_ollama_headers(),
            json={
                "model": LOCAL_VLM_MODEL,
                "messages": [
                    {
                        "role": "user",
                        "content": prompt,
                        "images": [image_b64],
                    }
                ],
                "stream": False,
                "options": {
                    "temperature": 0.0,
                    "num_predict": LOCAL_VLM_MAX_TOKENS,
                },
            },
            timeout=LOCAL_VLM_TIMEOUT,
        )
        if resp.status_code == 200:
            return resp.json().get("message", {}).get("content", "")
        return None
    except Exception as e:
        print(f"           VLM call failed: {e}")
        return None


# ---------------------------------------------------------------------------
# Qwen VL Max API calls (fallback when no GPU)
# ---------------------------------------------------------------------------

def check_qwen_availability() -> bool:
    """Check if Qwen VL Max API is configured and reachable."""
    if not QWEN_VLM_API_KEY:
        return False
    try:
        resp = requests.get(
            f"{QWEN_VLM_BASE_URL}/models",
            headers={"Authorization": f"Bearer {QWEN_VLM_API_KEY}"},
            timeout=10,
        )
        return resp.status_code == 200
    except Exception:
        return False


def _call_qwen(prompt: str, image_b64: str) -> Optional[str]:
    """Send a prompt + image to Qwen VL Max via OpenAI-compatible API."""
    try:
        resp = requests.post(
            f"{QWEN_VLM_BASE_URL}/chat/completions",
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {QWEN_VLM_API_KEY}",
            },
            json={
                "model": QWEN_VLM_MODEL,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:image/jpeg;base64,{image_b64}",
                                },
                            },
                            {
                                "type": "text",
                                "text": prompt,
                            },
                        ],
                    }
                ],
                "max_tokens": LOCAL_VLM_MAX_TOKENS,
                "temperature": 0.0,
            },
            timeout=QWEN_VLM_TIMEOUT,
        )
        if resp.status_code == 200:
            data = resp.json()
            return data["choices"][0]["message"]["content"]
        print(f"           Qwen API error: {resp.status_code} {resp.text[:200]}")
        return None
    except Exception as e:
        print(f"           Qwen API call failed: {e}")
        return None


def _call_vlm(prompt: str, image_b64: str) -> Optional[str]:
    """Route VLM call: local Ollama (GPU) or Qwen API (no GPU)."""
    if HAS_GPU:
        return _call_ollama(prompt, image_b64)
    return _call_qwen(prompt, image_b64)


# ---------------------------------------------------------------------------
# Response parsing (resilient to malformed JSON)
# ---------------------------------------------------------------------------

def _extract_fields_regex(obj_text: str) -> Optional[dict]:
    """Extract number and text from a malformed JSON object via regex."""
    num_match = re.search(r'"number"\s*:\s*(\d+)', obj_text)
    if not num_match:
        return None

    number = int(num_match.group(1))
    text_match = re.search(r'"text"\s*:\s*"([^"]*)"', obj_text)
    text = text_match.group(1) if text_match else ""

    return {"number": number, "text": text}


def _parse_response(raw: str) -> List[dict]:
    """Parse VLM JSON response into list of dicts.

    Resilient to truncated/malformed output from small models.
    """
    if not raw:
        return []

    text = raw.strip()
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    text = text.strip()

    arr_start = text.find("[")
    if arr_start < 0:
        return []

    array_text = text[arr_start:]

    # Fast path: valid JSON array.
    try:
        data = json.loads(array_text)
        return [item for item in data if isinstance(item, dict)]
    except json.JSONDecodeError:
        pass

    cleaned = re.sub(r",\s*([}\]])", r"\1", array_text)
    try:
        data = json.loads(cleaned)
        return [item for item in data if isinstance(item, dict)]
    except json.JSONDecodeError:
        pass

    # Fallback: extract individual objects via brace-depth scanning.
    results = []
    depth = 0
    start = -1
    for i, ch in enumerate(array_text):
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start >= 0:
                obj_text = array_text[start : i + 1]
                obj_text = re.sub(r",\s*\}", "}", obj_text)
                try:
                    item = json.loads(obj_text)
                    if isinstance(item, dict):
                        results.append(item)
                except json.JSONDecodeError:
                    extracted = _extract_fields_regex(obj_text)
                    if extracted is not None:
                        results.append(extracted)
                start = -1

    if results:
        print(f"           Salvaged {len(results)} entries from malformed response")

    return results


# ---------------------------------------------------------------------------
# Callout value helpers
# ---------------------------------------------------------------------------

def _value_to_display(value: int) -> str:
    """Convert a callout value to its circled Unicode display string."""
    if 1 <= value <= 20:
        return chr(0x2460 + value - 1)
    elif 21 <= value <= 35:
        return chr(0x3251 + value - 21)
    elif 36 <= value <= 50:
        return chr(0x32B1 + value - 36)
    else:
        return str(value)


def _item_to_callout(item: dict) -> Optional[LocalCallout]:
    """Convert a parsed JSON item to a LocalCallout (bbox defaults to 0)."""
    raw_number = item.get("number", "")
    raw_text = str(item.get("text", ""))

    try:
        value = int(raw_number)
    except (ValueError, TypeError):
        m = re.match(r"(\d+)", str(raw_number))
        value = int(m.group(1)) if m else 0

    if value < 1 or value > 999:
        return None

    number_str = str(raw_number)
    if any(0x3280 <= ord(ch) <= 0x32B0 for ch in number_str):
        return None

    display = _value_to_display(value)
    return LocalCallout(
        number=display,
        value=value,
        text=raw_text,
        bbox_pct=(0.0, 0.0, 0.0, 0.0),
    )


# ---------------------------------------------------------------------------
# Quadrant helpers
# ---------------------------------------------------------------------------

def _split_quadrants(
    image: np.ndarray, overlap: float = 0.15
) -> List[np.ndarray]:
    """Split image into 4 overlapping quadrants."""
    h, w = image.shape[:2]
    mid_y = h // 2
    mid_x = w // 2
    pad_y = int(h * overlap)
    pad_x = int(w * overlap)

    return [
        image[0 : mid_y + pad_y, 0 : mid_x + pad_x],
        image[0 : mid_y + pad_y, max(0, mid_x - pad_x) : w],
        image[max(0, mid_y - pad_y) : h, 0 : mid_x + pad_x],
        image[max(0, mid_y - pad_y) : h, max(0, mid_x - pad_x) : w],
    ]


def _deduplicate(
    combined: Dict[int, LocalCallout],
) -> Dict[int, LocalCallout]:
    """Remove hallucinated callouts with identical text repeated 5+ times."""
    text_counts: Dict[str, int] = {}
    for c in combined.values():
        normalized = c.text.strip()
        text_counts[normalized] = text_counts.get(normalized, 0) + 1

    suspicious = {t for t, count in text_counts.items() if count >= 5}
    if not suspicious:
        return combined

    filtered = {
        val: c
        for val, c in combined.items()
        if c.text.strip() not in suspicious
    }
    removed = len(combined) - len(filtered)
    if removed > 0:
        print(f"           Dedup: removed {removed} callout(s) with duplicate text")
    return filtered


# ---------------------------------------------------------------------------
# Main detection pipeline
# ---------------------------------------------------------------------------

def detect_callouts(image: np.ndarray) -> List[LocalCallout]:
    """Detect callout bubbles using VLM (content) + OCR (positioning).

    1. VLM scans quadrants to identify callout numbers and dimension text.
    2. PaddleOCR finds where each number appears in the full image.
    3. Results are merged: VLM text + OCR bbox.
    """
    h, w = image.shape[:2]
    is_large = max(h, w) > 2500

    if is_large:
        quadrants = _split_quadrants(image)
        quad_names = ["top-left", "top-right", "bottom-left", "bottom-right"]
    else:
        quadrants = [image]
        quad_names = ["full"]

    # Step 1: VLM identifies callouts (number + text, no bbox needed).
    combined: Dict[int, LocalCallout] = {}

    for qi, (quad, qname) in enumerate(zip(quadrants, quad_names)):
        quad_ds = _downscale(quad, 1600)
        print(
            f"         VLM quadrant {qi + 1}/{len(quadrants)} ({qname}, "
            f"{quad.shape[1]}x{quad.shape[0]} -> "
            f"{quad_ds.shape[1]}x{quad_ds.shape[0]}) ..."
        )

        qb64 = _encode_image_b64(quad_ds)
        raw = _call_vlm(LOCAL_VLM_PROMPT, qb64)
        if raw is None:
            print("           Failed or timed out")
            continue

        items = _parse_response(raw)
        print(f"           Found {len(items)} callout(s)")

        for item in items:
            callout = _item_to_callout(item)
            if callout is None:
                continue

            existing = combined.get(callout.value)
            if existing is None or len(callout.text) > len(existing.text):
                combined[callout.value] = callout

    if not combined:
        return []

    combined = _deduplicate(combined)
    print(f"         VLM total: {len(combined)} unique callout(s)")

    # Step 2: OCR locates the callout numbers in the full image.
    print(f"         OCR locating {len(combined)} callout(s) ...")
    try:
        ocr_positions = locate_numbers_ocr(image, list(combined.keys()))
    except Exception as exc:
        print(f"         OCR failed ({exc}), continuing without bbox positions")
        ocr_positions = {}
    print(f"         OCR found positions for {len(ocr_positions)} callout(s)")

    # Step 3: Merge VLM text with OCR positions.
    results = []
    for value, callout in sorted(combined.items()):
        if value in ocr_positions:
            x1, y1, x2, y2 = ocr_positions[value]
            bbox_pct = (
                x1 / w * 100,
                y1 / h * 100,
                (x2 - x1) / w * 100,
                (y2 - y1) / h * 100,
            )
        else:
            bbox_pct = (0.0, 0.0, 0.0, 0.0)

        results.append(LocalCallout(
            number=callout.number,
            value=callout.value,
            text=callout.text,
            bbox_pct=bbox_pct,
        ))

    return results


def bbox_pct_to_pixels(
    bbox_pct: Tuple[float, float, float, float],
    img_w: int,
    img_h: int,
) -> Tuple[int, int, int, int]:
    """Convert percentage-based bbox to pixel coordinates (x1, y1, x2, y2)."""
    x_pct, y_pct, w_pct, h_pct = bbox_pct
    x1 = int(x_pct / 100 * img_w)
    y1 = int(y_pct / 100 * img_h)
    x2 = int((x_pct + w_pct) / 100 * img_w)
    y2 = int((y_pct + h_pct) / 100 * img_h)

    x1 = max(0, x1)
    y1 = max(0, y1)
    x2 = min(img_w, x2)
    y2 = min(img_h, y2)

    # Ensure minimum bbox size for visibility.
    if x2 - x1 < 20:
        cx = (x1 + x2) // 2
        x1 = max(0, cx - 15)
        x2 = min(img_w, cx + 15)
    if y2 - y1 < 20:
        cy = (y1 + y2) // 2
        y1 = max(0, cy - 15)
        y2 = min(img_h, cy + 15)

    return (x1, y1, x2, y2)
