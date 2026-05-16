"""
Dimension text parser: extracts nominal value and tolerances from
engineering dimension strings.

Examples:
  "15.75±0.1"          -> nom="15.75",   tol_plus="+0.1",   tol_minus="-0.1"
  "15.75+0.1/-0"       -> nom="15.75",   tol_plus="+0.1",   tol_minus="0"
  "Phi45.00-0.02-0.05" -> nom="Phi45.00", tol_plus="-0.02",  tol_minus="-0.05"
  "M8x1.25-6H"         -> nom="M8x1.25-6H", tol_plus="",   tol_minus=""
  "R12.5±0.2"          -> nom="R12.5",   tol_plus="+0.2",   tol_minus="-0.2"
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class DimParsed:
    nominal: str
    tol_plus: str
    tol_minus: str


def parse_dimension(text: str) -> DimParsed:
    """Parse a dimension string into nominal value and tolerances."""
    s = text.strip()
    if not s:
        return DimParsed("", "", "")

    # Pattern 1: value ± tolerance  (e.g., "15.75±0.1", "R12.5±0.2")
    m = re.match(
        r"^([A-Za-z\u00d8\u03a6\u2300]*\d[\d.]*)"  # nominal (optional prefix + number)
        r"\s*[±]\s*"
        r"(\d[\d.]*)"  # tolerance value
        r"(.*)$",
        s,
    )
    if m:
        nom = m.group(1)
        tol = m.group(2)
        suffix = m.group(3).strip()
        if suffix:
            nom = nom + suffix if not tol else nom
        return DimParsed(nom, f"+{tol}", f"-{tol}")

    # Pattern 2: value +tol/-tol  (e.g., "15.15+0.1/-0", "15.15+0.1/0")
    m = re.match(
        r"^([A-Za-z\u00d8\u03a6\u2300]*\d[\d.]*)"
        r"\s*\+\s*(\d[\d.]*)"
        r"\s*/\s*-?\s*(\d[\d.]*)"
        r"(.*)$",
        s,
    )
    if m:
        return DimParsed(m.group(1), f"+{m.group(2)}", f"-{m.group(3)}")

    # Pattern 3: value +tol -tol  (e.g., "15.15+0.1 -0.05")
    m = re.match(
        r"^([A-Za-z\u00d8\u03a6\u2300]*\d[\d.]*)"
        r"\s*\+\s*(\d[\d.]*)"
        r"\s+-\s*(\d[\d.]*)"
        r"(.*)$",
        s,
    )
    if m:
        return DimParsed(m.group(1), f"+{m.group(2)}", f"-{m.group(3)}")

    # Pattern 4: value -tol -tol  (e.g., "Phi45.00-0.02 -0.05")
    m = re.match(
        r"^([A-Za-z\u00d8\u03a6\u2300]*\d[\d.]*)"
        r"\s*-\s*(\d[\d.]*)"
        r"\s+-\s*(\d[\d.]*)"
        r"(.*)$",
        s,
    )
    if m:
        return DimParsed(m.group(1), f"-{m.group(2)}", f"-{m.group(3)}")

    # Pattern 5: value +tol +0  (e.g., "15.15+0.1 0")
    m = re.match(
        r"^([A-Za-z\u00d8\u03a6\u2300]*\d[\d.]*)"
        r"\s*\+\s*(\d[\d.]*)"
        r"\s+(\d[\d.]*)"
        r"\s*$",
        s,
    )
    if m:
        return DimParsed(m.group(1), f"+{m.group(2)}", m.group(3))

    # No tolerance pattern matched — return as nominal only.
    return DimParsed(s, "", "")
