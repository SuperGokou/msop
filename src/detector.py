"""
Callout detection data model.

Kept as a shared dataclass used by annotator, vector_extractor,
and the processing pipeline.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple


@dataclass(frozen=True)
class CalloutResult:
    number: str
    value: int
    full_text: str
    bbox: Tuple[int, int, int, int]
    source: str = "vlm+ocr"
