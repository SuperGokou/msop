"""
Shared text normalization utilities for engineering dimension text.

Extracted from processing.py to avoid circular imports between
processing.py and correction_store.py.
"""
from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# Engineering symbol normalization
# ---------------------------------------------------------------------------

# Map variant Unicode chars to canonical engineering symbols.
SYMBOL_MAP = {
    "\u00d8": "\u03a6",   # O with stroke -> Phi (Greek)
    "\u00f8": "\u03c6",   # o with stroke -> phi (Greek)
    "\u2300": "\u03a6",   # Diameter sign -> Phi
    "\u2205": "\u03a6",   # Empty set -> Phi (often misused for diameter)
}

# Surface roughness / finish symbol normalization.
# Map variant forms to the canonical triangle-down (U+25BD).
SURFACE_SYMBOL_MAP = {
    "\u2207": "\u25bd",   # Nabla -> triangle-down
    "\u25bc": "\u25bd",   # Black down triangle -> triangle-down
}

# Known GD&T geometric characteristic symbols.
GDT_SYMBOLS = {
    "\u2225": "\u2225",   # parallel
    "\u2261": "\u2261",   # identical/parallel (three lines)
    "\u22A5": "\u22A5",   # perpendicular
    "\u25CB": "\u25CB",   # circle (concentricity/position)
    "\u25CE": "\u25CE",   # bullseye (concentricity)
    "\u2316": "\u2316",   # position
    "\u23E4": "\u23E4",   # straightness
    "\u25B1": "\u25B1",   # parallelogram (parallelism)
    "\u2312": "\u2312",   # arc (profile)
    "\u2313": "\u2313",   # profile of surface
}

_GDT_PATTERN = re.compile(
    r"^"
    r"([" + "".join(re.escape(s) for s in GDT_SYMBOLS) + r"])?"
    r"(\u03a6)?"                     # optional Phi (diameter modifier)
    r"(\d+\.?\d*)"                   # tolerance value (e.g. 0.1, 0.05)
    r"([A-Z]{1,3})"                  # 1-3 datum references (A, AB, ABC)
    r"$"
)


def format_gdt_frame(text: str) -> str:
    """Detect GD&T frame text and format with | separators.

    Input examples:
      "0.10A"      -> "|0.10|A"
      "0.1AB"      -> "|0.1|A|B"
      "0.05ABC"    -> "|0.05|A|B|C"

    Only triggers when the text ends with 1-3 uppercase datum letters
    preceded by a decimal tolerance value.
    """
    m = _GDT_PATTERN.match(text)
    if not m:
        return text

    symbol = m.group(1) or ""
    phi = m.group(2) or ""
    tol = m.group(3)
    datums = m.group(4)

    parts = []
    if symbol:
        parts.append(symbol)
    parts.append(phi + tol)
    parts.extend(list(datums))

    return "|".join(parts)


def normalize_dim_text(text: str) -> str:
    """Normalize engineering symbols in dimension text.

    - Replaces variant diameter chars with Phi
    - Strips leading surface roughness symbols
    - Detects GD&T feature control frames and formats with | separators
    - Cleans up whitespace
    """
    if not text:
        return text

    result = text
    for old, new in SYMBOL_MAP.items():
        result = result.replace(old, new)

    for old, new in SURFACE_SYMBOL_MAP.items():
        result = result.replace(old, new)

    # PDF fonts often render triangle-down as "V". Convert leading V before a digit.
    if len(result) >= 2 and result[0] == "V" and result[1] in "0123456789.":
        result = "\u25bd" + result[1:]

    # PDF fonts often render Phi as "0" or "O". Detect pattern:
    # leading 0/O followed by a diameter-like number (e.g., "030+/-0.05").
    if (
        len(result) >= 3
        and result[0] in ("0", "O")
        and result[1].isdigit()
        and result[1] != "0"  # "00.5" is legit, "045" = Phi 45
    ):
        result = "\u03a6" + result[1:]

    result = result.strip()
    result = format_gdt_frame(result)

    return result
