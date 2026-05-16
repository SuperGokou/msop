"""
DeepSeek API client: text-only batch parser for FAI structured data.

Sends callout texts (from either pdfplumber or MiniCPM-V) to DeepSeek
in a single batch call, returning structured 9-column FAI data.

Always text-only -- never sends images to DeepSeek.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import List, Optional

import requests

from src.config import (
    CORRECTIONS_MAX_EXAMPLES,
    DEEPSEEK_API_BASE,
    DEEPSEEK_API_KEY,
    DEEPSEEK_MAX_RETRIES,
    DEEPSEEK_MODEL,
    DEEPSEEK_SYSTEM_PROMPT,
    DEEPSEEK_TIMEOUT,
)


@dataclass(frozen=True)
class FAIResult:
    """Structured FAI data for a single callout."""

    number: int
    cc_sc: str = ""
    nominal: str = ""
    tol_plus: str = ""
    tol_minus: str = ""
    description: str = ""
    machine: str = ""
    fixture: str = ""


class DeepSeekError(Exception):
    """Raised when DeepSeek API call fails after retries."""


def _build_user_prompt(
    callouts: List[dict],
    corrections: Optional[List[dict]] = None,
) -> str:
    """Build the user prompt listing all callouts for batch parsing.

    If corrections are provided, they are injected as few-shot reference
    examples before the callout list to improve parsing accuracy.
    """
    lines = []

    # Inject few-shot examples from correction store.
    if corrections:
        lines.append(
            "Reference examples from previously verified dimensions:\n"
        )
        for corr in corrections[:CORRECTIONS_MAX_EXAMPLES]:
            raw = corr.get("raw_text", "")
            parts = []
            for key in ("nominal", "tol_plus", "tol_minus", "cc_sc",
                        "description", "machine", "fixture"):
                val = corr.get(key, "")
                if val:
                    parts.append(f'{key}="{val}"')
            fields_str = ", ".join(parts)
            lines.append(f'  Verified: "{raw}" => {fields_str}')
        lines.append("")

    lines.append("Parse the following callout entries:\n")
    for entry in callouts:
        num = entry.get("number", "?")
        text = entry.get("text", "")
        lines.append(f'- Callout {num}: "{text}"')
    return "\n".join(lines)


def _call_deepseek(user_prompt: str) -> str:
    """Call DeepSeek chat completion API with retry.

    Returns the assistant message content.
    Raises DeepSeekError after exhausting retries.
    """
    if not DEEPSEEK_API_KEY:
        raise DeepSeekError("DEEPSEEK_API_KEY not configured")

    last_error = None
    for attempt in range(DEEPSEEK_MAX_RETRIES):
        try:
            resp = requests.post(
                f"{DEEPSEEK_API_BASE}/chat/completions",
                headers={
                    "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": DEEPSEEK_MODEL,
                    "messages": [
                        {"role": "system", "content": DEEPSEEK_SYSTEM_PROMPT},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.0,
                    "max_tokens": 4096,
                },
                timeout=DEEPSEEK_TIMEOUT,
            )

            if resp.status_code == 200:
                content = resp.json()
                return (
                    content.get("choices", [{}])[0]
                    .get("message", {})
                    .get("content", "")
                )

            if resp.status_code == 429:
                wait = 2 ** (attempt + 1)
                print(f"           DeepSeek rate limited, waiting {wait}s ...")
                time.sleep(wait)
                continue

            last_error = f"HTTP {resp.status_code}: {resp.text[:200]}"

        except requests.exceptions.Timeout:
            last_error = "Request timed out"
        except Exception as e:
            last_error = str(e)

        if attempt < DEEPSEEK_MAX_RETRIES - 1:
            wait = 2 ** (attempt + 1)
            time.sleep(wait)

    raise DeepSeekError(
        f"DeepSeek API failed after {DEEPSEEK_MAX_RETRIES} attempts: "
        f"{last_error}"
    )


def _parse_response(raw: str) -> List[dict]:
    """Parse DeepSeek JSON array response."""
    if not raw:
        return []

    text = raw.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    text = text.strip()

    match = re.search(r"\[.*\]", text, re.DOTALL)
    if not match:
        return []

    try:
        data = json.loads(match.group())
    except json.JSONDecodeError:
        cleaned = re.sub(r",\s*([}\]])", r"\1", match.group())
        try:
            data = json.loads(cleaned)
        except json.JSONDecodeError:
            return []

    return [item for item in data if isinstance(item, dict)]


_CHUNK_SIZE = 10  # callouts per API call (keeps response fast)


def _parse_one_chunk(
    chunk: List[dict],
    corrections: Optional[List[dict]] = None,
) -> dict[int, dict]:
    """Send one chunk to DeepSeek and return {number: parsed_dict}."""
    user_prompt = _build_user_prompt(chunk, corrections=corrections)
    raw = _call_deepseek(user_prompt)
    items = _parse_response(raw)

    result_map: dict[int, dict] = {}
    for item in items:
        try:
            num = int(item.get("number", 0))
        except (ValueError, TypeError):
            continue
        result_map[num] = item
    return result_map


# Type alias for the correction retrieval callable.
# Accepts a list of callout texts, returns a list of correction dicts.
from typing import Callable
GetCorrections = Optional[Callable[[List[str]], List[dict]]]


def parse_callouts_batch(
    callouts: List[dict],
    get_corrections: GetCorrections = None,
) -> List[FAIResult]:
    """Parse a batch of callouts into structured FAI data.

    Splits into chunks of ~10 and sends them in parallel threads
    to avoid a single slow mega-prompt.

    Args:
        callouts: List of dicts with "number" (int) and "text" (str) keys.
        get_corrections: Optional callable that accepts a list of dimension
            texts and returns matching correction dicts for few-shot examples.

    Returns:
        List of FAIResult, one per input callout (same order).

    Raises:
        DeepSeekError: If ALL chunks fail after retries.
    """
    if not callouts:
        return []

    # Split into chunks.
    chunks = [
        callouts[i : i + _CHUNK_SIZE]
        for i in range(0, len(callouts), _CHUNK_SIZE)
    ]

    # Send chunks in parallel.
    from concurrent.futures import ThreadPoolExecutor, as_completed

    combined_map: dict[int, dict] = {}
    errors = []
    max_workers = min(len(chunks), 4)

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {}
        for idx, chunk in enumerate(chunks):
            # Retrieve corrections for this chunk's texts.
            chunk_corrections = None
            if get_corrections is not None:
                texts = [c.get("text", "") for c in chunk]
                try:
                    chunk_corrections = get_corrections(texts)
                except Exception:
                    pass  # Corrections are best-effort; proceed without.
            futures[pool.submit(
                _parse_one_chunk, chunk, chunk_corrections
            )] = idx

        for future in as_completed(futures):
            idx = futures[future]
            try:
                chunk_map = future.result()
                combined_map.update(chunk_map)
            except DeepSeekError as e:
                errors.append((idx, e))

    # If ALL chunks failed, raise.
    if errors and not combined_map:
        raise errors[0][1]

    if errors:
        print(
            f"           DeepSeek: {len(errors)}/{len(chunks)} chunk(s) "
            f"failed, {len(combined_map)} callouts parsed"
        )

    # Build results in original order.
    results: List[FAIResult] = []
    for entry in callouts:
        try:
            num = int(entry.get("number", 0))
        except (ValueError, TypeError):
            num = 0

        parsed = combined_map.get(num, {})
        results.append(FAIResult(
            number=num,
            cc_sc=str(parsed.get("cc_sc", "")),
            nominal=str(parsed.get("nominal", "")),
            tol_plus=str(parsed.get("tol_plus", "")),
            tol_minus=str(parsed.get("tol_minus", "")),
            description=str(parsed.get("description", "")),
            machine=str(parsed.get("machine", "")),
            fixture=str(parsed.get("fixture", "")),
        ))

    return results
