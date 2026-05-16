"""
Vector PDF spatial anchor pipeline.

Extracts callouts from vector PDFs by finding small circle-like Bezier
curves near plain ASCII digits, then grabbing nearby dimension text.

This approach is CPU-only and processes in under 1 second per page.

Circled numbers in these engineering PDFs are NOT Unicode glyphs -- they
are vector-drawn circles (Bezier curves) around plain digit characters.
So we match circle geometry to digit positions.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from src.config import CIRCLED_NUMBER_RANGES, MAX_CALLOUT_VALUE


@dataclass(frozen=True)
class VectorCallout:
    """A callout extracted from a vector PDF page."""
    number: str        # Display string (circled Unicode char if <= 50, else plain digits)
    value: int         # Numeric value (1-999)
    text: str          # Dimension text found nearby
    bbox_pts: Tuple[float, float, float, float]  # (x0, top, x1, bottom) in PDF points
    page_index: int


def _value_to_display(value: int) -> str:
    """Convert a callout value to its display string."""
    if 1 <= value <= 20:
        return chr(0x2460 + value - 1)
    elif 21 <= value <= 35:
        return chr(0x3251 + value - 21)
    elif 36 <= value <= 50:
        return chr(0x32B1 + value - 36)
    else:
        return str(value)


def _find_circle_curves(page) -> list:
    """Find small circle-like Bezier curves on a pdfplumber page.

    A circle in PDF is typically 4 cubic Bezier curves with ~12-13 points.
    We look for curves whose bounding box is roughly square and small
    (callout bubble size).
    """
    curves = page.curves or []
    circles = []

    for curve in curves:
        pts = curve.get("pts", [])
        if len(pts) < 8:
            continue

        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        w = max(xs) - min(xs)
        h = max(ys) - min(ys)

        # Callout circles are small and roughly square.
        if w < 3 or h < 3:
            continue
        if w > 40 or h > 40:
            continue
        aspect = w / h
        if aspect < 0.5 or aspect > 2.0:
            continue

        cx = (min(xs) + max(xs)) / 2
        cy = (min(ys) + max(ys)) / 2

        circles.append({
            "cx": cx,
            "cy": cy,
            "w": w,
            "h": h,
            "x0": min(xs),
            "y0": min(ys),
            "x1": max(xs),
            "y1": max(ys),
        })

    return circles


def _find_digits_in_circles(page_chars: list, circles: list) -> list:
    """Match digit characters to circle centers.

    Returns list of (circle, digit_value, digit_chars) tuples.
    A callout can be 1-3 digits (values 1-999).
    """
    # Characters that indicate a quantity prefix, not a callout.
    # e.g., "2-Φ15" = 2 holes of Φ15, "3*M8" = 3 threads of M8.
    _QTY_SUFFIX = {"-", "*", "\u00d7"}  # dash, asterisk, multiplication

    results = []

    for circ in circles:
        cx, cy = circ["cx"], circ["cy"]
        radius = max(circ["w"], circ["h"]) / 2

        # Find all digit chars whose center is inside this circle.
        digits_inside = []
        for ch in page_chars:
            txt = ch.get("text", "")
            if not txt or not txt.isdigit():
                continue
            ch_cx = (ch["x0"] + ch["x1"]) / 2
            ch_cy = (ch["top"] + ch["bottom"]) / 2
            dist = math.sqrt((ch_cx - cx) ** 2 + (ch_cy - cy) ** 2)
            if dist < radius + 2:
                digits_inside.append(ch)

        if not digits_inside:
            continue

        # Sort digits left-to-right to form the number.
        digits_inside.sort(key=lambda c: c["x0"])
        value_str = "".join(c["text"] for c in digits_inside)

        try:
            value = int(value_str)
        except ValueError:
            continue

        if value < 1 or value > MAX_CALLOUT_VALUE:
            continue

        # Reject if the digit is a quantity prefix: check for "-", "*"
        # immediately after the last digit char (e.g., "2-Φ15").
        last_digit = digits_inside[-1]
        is_qty_prefix = False
        for ch in page_chars:
            txt = ch.get("text", "")
            if txt not in _QTY_SUFFIX:
                continue
            # Must be immediately to the right of the last digit.
            gap = ch["x0"] - last_digit["x1"]
            y_diff = abs(
                (ch["top"] + ch["bottom"]) / 2
                - (last_digit["top"] + last_digit["bottom"]) / 2
            )
            if 0 <= gap < 3 and y_diff < 3:
                is_qty_prefix = True
                break

        if is_qty_prefix:
            continue

        results.append((circ, value, digits_inside))

    return results


def _grab_dimension_text(
    page_chars: list,
    anchor_x1: float,
    anchor_cy: float,
    y_tolerance: float = 8.0,
    max_right_dist: float = 200.0,
    max_left_dist: float = 200.0,
) -> str:
    """Grab dimension text near a callout circle.

    Two-pass approach for stacked tolerances:
      1. Narrow Y band finds the baseline text run.
      2. Wider Y band (only within the baseline X range) finds
         superscript/subscript tolerance chars.

    Example: ``19.00`` baseline with ``+0`` above and ``-0.06``
    below is formatted as ``19.00+0/-0.06``.
    """
    # --- Pass 1: baseline chars (narrow Y) ---
    right_base: list = []
    left_base: list = []

    for ch in page_chars:
        txt = ch.get("text", "")
        if not txt:
            continue
        ch_cy = (ch["top"] + ch["bottom"]) / 2
        if abs(ch_cy - anchor_cy) > y_tolerance:
            continue
        gap_right = ch["x0"] - anchor_x1
        gap_left = anchor_x1 - ch["x1"]
        if 0 < gap_right <= max_right_dist:
            right_base.append(ch)
        elif 0 < gap_left <= max_left_dist:
            left_base.append(ch)

    def _first_run(chars: list, max_gap: float = 15.0) -> list:
        if not chars:
            return []
        chars_sorted = sorted(chars, key=lambda c: c["x0"])
        run = [chars_sorted[0]]
        for i in range(1, len(chars_sorted)):
            gap = chars_sorted[i]["x0"] - chars_sorted[i - 1]["x1"]
            if gap > max_gap:
                break
            run.append(chars_sorted[i])
        return run

    def _read_run(chars: list) -> str:
        return "".join(c["text"] for c in chars).strip()

    # Get raw text run (right preferred).
    raw_run = _first_run(right_base) or _first_run(left_base)
    if not raw_run:
        return ""

    # --- Stacked tolerance detection ---
    # If chars in the run span multiple Y levels (>3pt apart),
    # separate into baseline / upper / lower and format properly.
    cy_vals = [(c["top"] + c["bottom"]) / 2 for c in raw_run]
    y_span = max(cy_vals) - min(cy_vals)

    if y_span < 4.0 or len(raw_run) < 4:
        # All on one line, or too few chars for a stacked tolerance
        # (need at least nominal + tolerance digits).
        return _read_run(raw_run)

    # Find the baseline Y: the Y level with the most chars.
    from collections import Counter
    y_clusters = Counter(round(cy, 0) for cy in cy_vals)
    baseline_y = y_clusters.most_common(1)[0][0]

    threshold = 3.5  # pt separation to be considered a different level

    base_chars: list = []
    upper_chars: list = []
    lower_chars: list = []

    for c in raw_run:
        cy = (c["top"] + c["bottom"]) / 2
        dy = cy - baseline_y
        if dy < -threshold:
            upper_chars.append(c)
        elif dy > threshold:
            lower_chars.append(c)
        else:
            base_chars.append(c)

    base_text = _read_run(sorted(base_chars, key=lambda c: c["x0"]))
    upper_text = _read_run(sorted(upper_chars, key=lambda c: c["x0"]))
    lower_text = _read_run(sorted(lower_chars, key=lambda c: c["x0"]))

    if not upper_text and not lower_text:
        return base_text

    # Baseline must form a real nominal value (3+ chars like "19.00").
    if len(base_chars) < 3:
        return _read_run(raw_run)

    # Validate: at least one side must look like a tolerance
    # (starts with +/- or is a pure decimal number).
    def _is_tolerance(s: str) -> bool:
        if not s:
            return False
        if s[0] in ("+", "-"):
            return True
        # Pure number like "0", "0.06", "05" — could be tolerance.
        import re
        return bool(re.match(r"^\d+\.?\d*$", s))

    if not _is_tolerance(upper_text) and not _is_tolerance(lower_text):
        # Neither side looks like a tolerance — don't split.
        return _read_run(raw_run)

    result = base_text
    if upper_text:
        if upper_text[0] not in ("+", "-"):
            upper_text = "+" + upper_text
        result += upper_text
    if lower_text:
        if lower_text[0] not in ("+", "-"):
            lower_text = "-" + lower_text
        result += "/" + lower_text

    return result


def _grab_vertical_text(
    page_chars: list,
    anchor_cx: float,
    anchor_y0: float,
    anchor_y1: float,
    x_tolerance: float = 12.0,
    max_dist: float = 200.0,
) -> str:
    """Grab vertically-oriented dimension text above or below a callout.

    Engineering drawings use 90-degree-rotated text for vertical dimensions.
    Characters are stacked in a narrow X band, read bottom-to-top (ISO/GB).
    Handles stacked tolerances at different X levels within the column.
    """
    above: list = []
    below: list = []

    for ch in page_chars:
        txt = ch.get("text", "")
        if not txt:
            continue
        ch_cx = (ch["x0"] + ch["x1"]) / 2
        if abs(ch_cx - anchor_cx) > x_tolerance:
            continue
        ch_cy = (ch["top"] + ch["bottom"]) / 2
        if ch_cy < anchor_y0 and anchor_y0 - ch_cy <= max_dist:
            above.append(ch)
        elif ch_cy > anchor_y1 and ch_cy - anchor_y1 <= max_dist:
            below.append(ch)

    def _vertical_run(chars: list, from_above: bool) -> list:
        """Get contiguous vertical run of chars nearest the circle."""
        if not chars:
            return []
        # Sort by distance from circle (closest first).
        if from_above:
            chars_sorted = sorted(chars, key=lambda c: -c["top"])
        else:
            chars_sorted = sorted(chars, key=lambda c: c["top"])

        run = [chars_sorted[0]]
        for i in range(1, len(chars_sorted)):
            prev = chars_sorted[i - 1]
            curr = chars_sorted[i]
            if from_above:
                gap = prev["top"] - curr["bottom"]
            else:
                gap = curr["top"] - prev["bottom"]
            if gap > 15:
                break
            run.append(curr)
        return run

    above_run = _vertical_run(above, True)
    below_run = _vertical_run(below, False)

    # Prefer direction with more characters.
    run = above_run if len(above_run) >= len(below_run) else below_run
    if not run:
        return ""

    # --- Stacked tolerance detection (X-level separation) ---
    # In vertical text, stacked tolerances sit at different X offsets.
    cx_vals = [(c["x0"] + c["x1"]) / 2 for c in run]
    x_span = max(cx_vals) - min(cx_vals)

    if x_span < 4.0 or len(run) < 4:
        # All in one column -- simple read bottom-to-top.
        run_sorted = sorted(run, key=lambda c: -c["top"])
        return "".join(c["text"] for c in run_sorted).strip()

    # Find baseline X: the X level with the most chars.
    from collections import Counter
    x_clusters = Counter(round(cx, 0) for cx in cx_vals)
    baseline_x = x_clusters.most_common(1)[0][0]

    threshold = 3.5
    base_chars: list = []
    left_chars: list = []
    right_chars: list = []

    for c in run:
        cx = (c["x0"] + c["x1"]) / 2
        dx = cx - baseline_x
        if dx < -threshold:
            left_chars.append(c)
        elif dx > threshold:
            right_chars.append(c)
        else:
            base_chars.append(c)

    def _read_vertical(chars: list) -> str:
        s = sorted(chars, key=lambda c: -c["top"])
        return "".join(c["text"] for c in s).strip()

    base_text = _read_vertical(base_chars)
    left_text = _read_vertical(left_chars)
    right_text = _read_vertical(right_chars)

    if not left_text and not right_text:
        return base_text

    if len(base_chars) < 3:
        return _read_vertical(run)

    # Determine which side is upper/lower tolerance.
    # In CCW-rotated vertical text, left = upper (+), right = lower (-).
    upper_text = left_text
    lower_text = right_text

    def _is_tolerance(s: str) -> bool:
        if not s:
            return False
        if s[0] in ("+", "-"):
            return True
        return bool(re.match(r"^\d+\.?\d*$", s))

    if not _is_tolerance(upper_text) and not _is_tolerance(lower_text):
        return _read_vertical(run)

    result = base_text
    if upper_text:
        if upper_text[0] not in ("+", "-"):
            upper_text = "+" + upper_text
        result += upper_text
    if lower_text:
        if lower_text[0] not in ("+", "-"):
            lower_text = "-" + lower_text
        result += "/" + lower_text

    return result


_NOTE_PATTERN = re.compile(
    r"(?:"
    r"材质|外观|功能|要求|重量|全检|台阶面"
    r"|TMD|检验|供应商|标准|规格|备注"
    r"|[：。；，]"  # Chinese punctuation = sentence text, not dims
    r"|^\d+\.\s*[\u4e00-\u9fff]"  # "1.材质" numbered list
    r"|^▼"  # filled triangle = note marker
    r")",
    re.UNICODE,
)


def _detect_gdt_frame(
    page,
    anchor_cx: float,
    anchor_cy: float,
    search_dist: float = 150.0,
) -> Optional[str]:
    """Detect a GD&T feature control frame near a callout circle.

    Looks for rectangular frames (horizontal + vertical line pairs)
    to the left of the callout, reads text inside each cell, and
    identifies the GD&T symbol from diagonal lines in the first cell.

    Returns formatted text like ``//|0.2|A`` or ``None`` if no frame found.
    """
    lines = page.lines or []
    chars = page.chars or []

    # Find horizontal line pairs forming frame top/bottom.
    h_lines = [
        l for l in lines
        if abs(l["top"] - l["bottom"]) < 1
        and l["x1"] < anchor_cx + 5
        and l["x0"] > anchor_cx - search_dist
        and abs(((l["top"] + l["bottom"]) / 2) - anchor_cy) < 20
    ]
    if len(h_lines) < 2:
        return None

    # Group into top/bottom pairs: two H-lines with matching X range
    # and ~10-20pt vertical gap.
    h_lines.sort(key=lambda l: l["top"])
    best_frame = None

    for i, top_line in enumerate(h_lines):
        for bot_line in h_lines[i + 1 :]:
            gap = bot_line["top"] - top_line["top"]
            if gap < 8 or gap > 25:
                continue
            # X ranges must overlap significantly.
            x_overlap = min(top_line["x1"], bot_line["x1"]) - max(
                top_line["x0"], bot_line["x0"]
            )
            if x_overlap < 15:
                continue
            frame_w = max(top_line["x1"], bot_line["x1"]) - min(
                top_line["x0"], bot_line["x0"]
            )
            if best_frame is None or frame_w > best_frame[2]:
                best_frame = (
                    min(top_line["x0"], bot_line["x0"]),
                    top_line["top"],
                    max(top_line["x1"], bot_line["x1"]),
                    bot_line["top"],
                )

    if best_frame is None:
        return None

    fx0, fy0, fx1, fy1 = best_frame

    # Find vertical divider lines inside the frame.
    v_dividers = sorted(set(
        round(l["x0"], 0)
        for l in lines
        if abs(l["x0"] - l["x1"]) < 1
        and fx0 - 2 <= l["x0"] <= fx1 + 2
        and l["top"] <= fy1 + 2
        and l["bottom"] >= fy0 - 2
    ))

    if len(v_dividers) < 2:
        return None

    # Build cell boundaries from vertical dividers.
    cells: list = []
    for j in range(len(v_dividers) - 1):
        cells.append((v_dividers[j], v_dividers[j + 1]))

    if not cells:
        return None

    # Read text from each cell.
    cell_texts: list = []
    for cx0, cx1 in cells:
        cell_chars = sorted(
            [
                c
                for c in chars
                if c["x0"] >= cx0 - 1
                and c["x1"] <= cx1 + 1
                and c["top"] >= fy0 - 1
                and c["bottom"] <= fy1 + 1
            ],
            key=lambda c: c["x0"],
        )
        cell_texts.append("".join(c["text"] for c in cell_chars).strip())

    # Identify GD&T symbol in the first cell (usually vector graphic).
    symbol = cell_texts[0] if cell_texts else ""
    if not symbol:
        # No text in first cell — detect from diagonal lines.
        symbol = _identify_gdt_symbol(lines, cells[0][0], cells[0][1], fy0, fy1)

    # Build result: skip empty leading cells.
    parts = [p for p in ([symbol] + cell_texts[1:]) if p]
    if not parts:
        return None

    return "|".join(parts)


def _identify_gdt_symbol(
    lines: list,
    x0: float,
    x1: float,
    y0: float,
    y1: float,
) -> str:
    """Identify a GD&T symbol from diagonal/curved lines in a cell."""
    # Find diagonal lines inside the cell.
    diag = []
    for l in lines:
        lx0, lx1 = min(l["x0"], l["x1"]), max(l["x0"], l["x1"])
        ly0, ly1 = min(l["top"], l["bottom"]), max(l["top"], l["bottom"])
        if lx0 >= x0 - 1 and lx1 <= x1 + 1 and ly0 >= y0 - 1 and ly1 <= y1 + 1:
            dx = abs(l["x1"] - l["x0"])
            dy = abs(l["bottom"] - l["top"])
            if dx > 2 and dy > 2:
                diag.append(l)

    if len(diag) >= 4:
        # 4+ diagonal lines = parallelogram (flatness ▱)
        return "\u25b1"
    if len(diag) >= 2:
        # 2 parallel diagonal lines = parallelism //
        return "//"
    if len(diag) == 1:
        # Single diagonal = angularity
        return "\u2220"

    return ""


def _score_dim_text(text: str) -> float:
    """Score how likely a string is to be valid dimension text.

    Returns 0.0 (bad) to 1.0 (good). Used to pick the best candidate
    when text is found in multiple directions around a callout.
    """
    if not text:
        return 0.0

    score = 0.0

    # Contains digits -- dimension text almost always has numbers.
    has_digits = any(c.isdigit() for c in text)
    if has_digits:
        score += 0.25

    # Contains decimal point -- nominal values use decimals.
    if "." in text:
        score += 0.15

    # Contains tolerance symbols (+, -, ±).
    if any(c in text for c in "+-\u00b1"):
        score += 0.2

    # Contains engineering prefixes (Phi, R, M, C, diameter sign).
    if any(c in text for c in "\u03a6\u03c6\u00d8\u2300RMC"):
        score += 0.1

    # Reasonable length: 3-30 chars.
    if 3 <= len(text) <= 30:
        score += 0.15
    elif len(text) < 3:
        score += 0.02

    # Penalize: Chinese characters (notes, not dimensions).
    chinese = sum(1 for c in text if "\u4e00" <= c <= "\u9fff")
    if chinese > 0:
        score -= 0.2 * min(chinese / len(text), 1.0)

    # Penalize: just plain digits (likely a callout number, not dimension).
    if text.isdigit():
        score -= 0.3

    return max(0.0, min(1.0, score))


def _is_note_text(text: str) -> bool:
    """Check if grabbed text is definitely a note/spec, not a dimension.

    Only returns True for strong indicators (Chinese punctuation,
    sentences, spec keywords).  Single Chinese chars or short text
    are NOT classified as notes — they get cleared but the callout
    is kept.
    """
    if not text:
        return False
    # Chinese punctuation = sentence/note text, never dimension.
    if any(ch in text for ch in "：。；，"):
        return True
    chinese_chars = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    # 5+ Chinese chars = definitely a note sentence.
    if chinese_chars >= 5:
        return True
    if _NOTE_PATTERN.search(text):
        return True
    return False


def is_vector_pdf(pdf_path: Path) -> bool:
    """Check if a PDF is vector (has extractable text chars > 50)."""
    try:
        import pdfplumber
        with pdfplumber.open(str(pdf_path)) as pdf:
            total_chars = 0
            for page in pdf.pages:
                chars = page.chars or []
                total_chars += len(chars)
                if total_chars > 50:
                    return True
            return total_chars > 50
    except Exception:
        return False


def extract_callouts_from_vector_pdf(
    pdf_path: Path,
) -> List[Tuple[int, List[VectorCallout]]]:
    """Extract callouts from all pages of a vector PDF.

    Returns a list of (page_index, callouts) tuples.
    Each page's callouts are sorted by value.
    """
    import pdfplumber

    results: List[Tuple[int, List[VectorCallout]]] = []

    with pdfplumber.open(str(pdf_path)) as pdf:
        for page_idx, page in enumerate(pdf.pages):
            chars = page.chars or []
            circles = _find_circle_curves(page)

            if not circles:
                results.append((page_idx, []))
                continue

            # Match digits to circles.
            matches = _find_digits_in_circles(chars, circles)

            callouts: List[VectorCallout] = []
            used_values = set()

            # Pre-filter: exclude digits inside any callout circle
            # so text grabs never pick up adjacent callout numbers.
            circled_char_ids: set = set()
            for _, _, dchars in matches:
                for dc in dchars:
                    circled_char_ids.add(id(dc))
            text_chars = [c for c in chars if id(c) not in circled_char_ids]

            for circ, value, digit_chars in matches:
                if value in used_values:
                    continue
                used_values.add(value)

                # Try GD&T frame detection first.
                anchor_x1 = circ["x1"]
                anchor_cy = circ["cy"]
                dim_text = _detect_gdt_frame(
                    page, circ["cx"], anchor_cy
                )

                if not dim_text:
                    # Search all directions, score, pick the best.
                    # Use text_chars (excludes callout circle digits).
                    h_text = _grab_dimension_text(
                        text_chars, anchor_x1, anchor_cy
                    ) or ""
                    v_text = _grab_vertical_text(
                        text_chars, circ["cx"], circ["y0"], circ["y1"]
                    ) or ""

                    h_score = _score_dim_text(h_text)
                    v_score = _score_dim_text(v_text)

                    dim_text = v_text if v_score > h_score else h_text

                # Definite notes/specs → clear text but keep the callout.
                # The callout position is correct; let DeepSeek or user
                # fill in the dimension text later.
                if _is_note_text(dim_text):
                    dim_text = ""

                # Garbled text (merged callout numbers) → keep callout,
                # clear text so user/DeepSeek can fill it.
                if dim_text and dim_text.isdigit() and len(dim_text) >= 4:
                    try:
                        if int(dim_text) > 999:
                            dim_text = ""
                    except ValueError:
                        pass

                display = _value_to_display(value)
                callouts.append(VectorCallout(
                    number=display,
                    value=value,
                    text=dim_text,
                    bbox_pts=(
                        circ["x0"],
                        circ["y0"],
                        circ["x1"],
                        circ["y1"],
                    ),
                    page_index=page_idx,
                ))

            callouts.sort(key=lambda c: c.value)
            results.append((page_idx, callouts))

    return results


def vector_callouts_to_pixel_coords(
    callouts: List[VectorCallout],
    page_width_pts: float,
    page_height_pts: float,
    image_width_px: int,
    image_height_px: int,
) -> List["CalloutResult"]:
    """Convert VectorCallout PDF-point coords to pixel coords.

    Returns CalloutResult objects compatible with the existing pipeline.
    """
    from src.detector import CalloutResult

    scale_x = image_width_px / page_width_pts
    scale_y = image_height_px / page_height_pts

    results = []
    for vc in callouts:
        x0, y0, x1, y1 = vc.bbox_pts
        # PDF coords have origin at bottom-left; image coords at top-left.
        # pdfplumber already converts to top-left origin, so direct scaling.
        px0 = int(x0 * scale_x)
        py0 = int(y0 * scale_y)
        px1 = int(x1 * scale_x)
        py1 = int(y1 * scale_y)

        # Expand bbox slightly for visibility.
        pad = 5
        px0 = max(0, px0 - pad)
        py0 = max(0, py0 - pad)
        px1 = min(image_width_px, px1 + pad)
        py1 = min(image_height_px, py1 + pad)

        full_text = f"{vc.number} {vc.text}" if vc.text else vc.number

        results.append(CalloutResult(
            number=vc.number,
            value=vc.value,
            full_text=full_text,
            bbox=(px0, py0, px1, py1),
            source="vector",
        ))

    return results
