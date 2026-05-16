# Blueprint Vision — Comprehensive Optimization Prompt

> Paste this entire prompt into Claude Code. It's organized into 5 phases.
> After each phase, Claude Code should commit and summarize what changed before moving on.
> Estimated total time: 45-60 minutes.

---

## Context

This is the Blueprint Vision project — an engineering drawing callout detector.
The pipeline: PDF/Image → callout detection (vector or VLM) → FAI enrichment (DeepSeek or dim_parser) → annotated output + CSV/PPTX export.

I need you to implement the following optimizations across 5 phases. Work through them in order. After each phase, run a quick sanity check (import the modified modules, confirm no syntax errors), then git commit with a descriptive message before moving to the next phase.

Do NOT refactor unrelated code. Only touch what's specified.

---

## Phase 1: Security & Stability Fixes (critical)

### 1A. SQL injection fix in `web/correction_store.py`

The `find_similar()` method formats `seen_ids` directly into SQL strings via `.format()`. This is a SQL injection vector. Fix ALL three tier queries (Tier 1, 2, and 3) to use parameterized placeholders.

Replace patterns like:
```python
"WHERE numeric_sig = ? AND id NOT IN ({})".format(
    ",".join(str(i) for i in seen_ids) if seen_ids else "0"
)
```

With proper parameterized queries using `?` placeholders:
```python
placeholders = ",".join("?" for _ in seen_ids) if seen_ids else "0"
query = f"SELECT * FROM corrections WHERE numeric_sig = ? AND id NOT IN ({placeholders}) ORDER BY updated_at DESC LIMIT ?"
params = [numeric_sig] + list(seen_ids) + [remaining]
```

When `seen_ids` is empty, use a condition that's always true (e.g., `1=1`) instead of `id NOT IN (0)`.

### 1B. Memory leaks in `web/server.py`

Three separate leaks to fix:

**Leak 1: `_jpeg_cache` grows without bound.**
Add an LRU-style eviction. Use `collections.OrderedDict` or just cap the dict at 500 entries — when a new entry would exceed the cap, pop the oldest. Add a helper function `_cache_put(key, data)` that handles eviction.

**Leak 2: `_event_queues` never cleaned up.**
After the `job_stream` SSE generator finishes (after `job_done` event), remove the queue from `_event_queues`. Add cleanup at the end of the generator:
```python
def _generate():
    try:
        while True:
            # ... existing logic ...
    finally:
        _event_queues.pop(job_id, None)
```

**Leak 3: Temp directories never deleted.**
In the `upload_files` endpoint, store `tmp_dir` in a dict keyed by `job_id`. Add a cleanup endpoint or clean up when the job completes. At minimum, add a `try/finally` in `process_job()` in `web/processing.py` that calls `shutil.rmtree(tmp_dir, ignore_errors=True)` after all files are processed. You'll need to pass `tmp_dir` into `process_job` or derive it from the file paths.

### 1C. Per-chunk DeepSeek fallback in `src/api_client.py`

In `parse_callouts_batch()`, when individual chunks fail, those callouts get empty FAI fields. Fix this: when a chunk fails, fall back to dim_parser for that chunk's callouts specifically.

In the `as_completed` loop, when a future raises `DeepSeekError`:
1. Catch the error
2. Import and call `parse_dimension` from `web.dim_parser` on each callout's text in that chunk
3. Build a partial result map with at least nominal/tol_plus/tol_minus populated
4. Merge into `combined_map`

This way partial DeepSeek failures degrade gracefully instead of producing blank rows.

**Commit after Phase 1 with message: "fix: security, memory leaks, per-chunk fallback"**

---

## Phase 2: Leader Line Text Association (biggest accuracy win)

This is the core fix for the problem where vector extraction finds the callout circle correctly but grabs the WRONG dimension text, because text can be in any direction relative to the circle.

### 2A. Add leader line following to `src/vector_extractor.py`

Create a new function at module level:

```python
def _follow_leader_lines(
    page,
    circles: list,
    matches: list,
    text_chars: list,
) -> dict[int, str]:
    """Follow leader lines from callout circles to find associated text.

    Returns: {callout_value: dimension_text} for callouts where a leader line was found.
    """
```

Implementation:

1. **Collect candidate leader lines from `page.lines`:**
   - Filter out lines that are clearly drawing geometry:
     - Lines spanning > 40% of page width OR > 40% of page height (border lines, section lines)
     - Lines inside the title block region (y > 75% page height AND x > 50% page width)
     - Perfectly horizontal or vertical lines longer than 100pts that form grid/border patterns
   - Keep remaining lines as leader candidates

2. **For each matched callout circle, find lines with an endpoint near the circle:**
   - "Near" = endpoint within `(circle_radius + 6)` pts of the circle center
   - The OTHER endpoint of the line is the "far point"

3. **Build line chains:**
   - From the far point, look for another line whose endpoint is within 3pts
   - Follow the chain (max 4 segments — leader lines rarely have more bends)
   - The final far point of the chain is the "text anchor"
   - IMPORTANT: if the far point lands inside ANOTHER callout circle, this is a connecting line between callouts, NOT a leader — skip it

4. **Grab text at the text anchor:**
   - Use the existing `_grab_dimension_text(text_chars, anchor_x, anchor_y, y_tolerance=6, max_right_dist=100, max_left_dist=100)` with TIGHT tolerances
   - Also try `_grab_vertical_text(text_chars, anchor_x, anchor_y - 5, anchor_y + 5)` for vertical dimensions
   - Take whichever scores higher via `_score_dim_text()`

5. Return the mapping of callout_value → text for all successful matches.

### 2B. Add 8-direction search with ownership

Create another function:

```python
def _search_with_ownership(
    text_chars: list,
    unmatched_circles: list,  # list of (circ, value) tuples
    claimed_char_ids: set[int],  # char IDs already claimed by leader-line matches
) -> dict[int, str]:
    """Search 8 directions with text ownership to prevent double-assignment."""
```

Implementation:

1. For each unmatched callout, search in 8 directions from the circle center: N, NE, E, SE, S, SW, W, NW
2. For each direction, define a search cone:
   - Width: ±30° from the ray direction
   - Max distance: 150pts from circle center
   - Only consider chars NOT in `claimed_char_ids`
3. For each direction, collect text chars in the cone, build a text string using `_first_run` logic (group nearby chars into a contiguous run)
4. Score each direction's text with `_score_dim_text()`
5. Pick the highest-scoring direction
6. Add the winning chars' `id()`s to `claimed_char_ids` so no other callout can claim them
7. Process callouts in order of FEWEST candidates first (most constrained first) to reduce conflicts

### 2C. Integrate into `extract_callouts_from_vector_pdf`

Replace the existing per-callout text grabbing loop (the `for circ, value, digit_chars in matches:` block) with a 3-tier approach:

```python
# --- Tier 1: Leader line following ---
leader_results = _follow_leader_lines(page, circles, matches, text_chars)

# Track which chars are claimed by leader results
claimed_char_ids = set()
for value, text in leader_results.items():
    # Add char IDs from the text to claimed set
    # (you'll need to return char references from _follow_leader_lines
    #  or re-scan to find which chars form the text)

# --- Tier 2: 8-direction ownership search ---
unmatched = [(circ, value) for circ, value, _ in matches if value not in leader_results]
ownership_results = _search_with_ownership(text_chars, unmatched, claimed_char_ids)

# --- Tier 3: Original fallback ---
# For anything still unmatched, use existing _grab_dimension_text + _grab_vertical_text

# Merge all results and build VectorCallout objects
for circ, value, digit_chars in matches:
    if value in leader_results:
        dim_text = leader_results[value]
        text_source = "leader"
    elif value in ownership_results:
        dim_text = ownership_results[value]
        text_source = "proximity"
    else:
        # existing fallback code
        text_source = "fallback"
```

### 2D. Testing

After implementing, test against ANY vector PDF you have access to in the project. Print diagnostic output showing:
- Total callouts found
- How many resolved via each tier (leader / proximity / fallback)
- The actual text grabbed for each callout

**Commit: "feat: leader-line text association with 3-tier fallback"**

---

## Phase 3: Detection Pipeline Improvements

### 3A. Hybrid vector + VLM mode in `web/processing.py`

Currently if `_try_vector_extraction` returns `None` (or finds 0 callouts), the whole page falls through to VLM. But vector might find 6 out of 9 callouts — there's no way to fill the gaps.

Add a gap-detection heuristic in `process_job()`, after vector extraction:

```python
if vector_results is not None and pi < len(vector_results):
    callout_dicts = vector_results[pi]
    pipeline = "vector"

    # Gap detection: if vector found callouts but there are suspicious gaps
    # in the number sequence, run VLM to find missing ones
    if callout_dicts and not fast_mode:
        found_values = {cd["number"] for cd in callout_dicts}
        max_val = max(found_values) if found_values else 0
        expected = set(range(1, max_val + 1))
        missing = expected - found_values

        # If >30% of expected callouts are missing, supplement with VLM
        if missing and len(missing) / max_val > 0.3:
            print(f"         Vector found {len(found_values)}/{max_val}, "
                  f"running VLM to fill {len(missing)} gaps...")
            vlm_dicts = _vlm_detect(img)
            # Only add VLM results for callout numbers NOT already found by vector
            for vd in vlm_dicts:
                if vd["number"] not in found_values:
                    callout_dicts.append(vd)
                    found_values.add(vd["number"])
            pipeline = "vector+vlm_hybrid"
```

### 3B. Fix DeepSeek N+1 query pattern in `web/processing.py`

In `_enrich_with_deepseek()`, the `get_corrections` callable loops over each text individually:

```python
for text in texts:
    for corr in corr_store.find_similar(text, limit=...):
```

This does N separate SQLite queries. Optimize `CorrectionStore` by adding a batch method:

In `web/correction_store.py`, add:

```python
def find_similar_batch(self, texts: List[str], limit: int = 5) -> List[dict]:
    """Find similar corrections for multiple texts in fewer queries.

    Collects all normalized texts, numeric sigs, and nominals,
    then runs 3 queries (one per tier) with IN clauses.
    """
```

Implementation:
1. Normalize all texts, extract numeric sigs and nominals
2. Tier 1: `WHERE normalized IN (?, ?, ...)` — one query for all exact matches
3. Tier 2: `WHERE numeric_sig IN (?, ?, ...) AND id NOT IN (...)` — one query
4. Tier 3: `WHERE nominal IN (?, ?, ...) AND id NOT IN (...)` — one query
5. Deduplicate results, cap at `limit`

Then update `_enrich_with_deepseek()` to use the batch method.

### 3C. Strengthen OCR callout disambiguation in `src/local_vlm.py`

In `locate_numbers_ocr()`, add a shape-based filter to prefer digit boxes that look like callout numbers (roughly square, small):

After the existing `max_box_size` filter, add:
```python
# Prefer roughly square boxes (callout circles produce ~square OCR boxes)
aspect = max(w, h) / max(min(w, h), 1)
# Callout number boxes are roughly square (aspect < 2.5)
# and small (area < 3000 sq px)
area = w * h
if aspect > 3.0 or area > 5000:
    continue  # Too rectangular or too large — likely dimension text, not a circled number
```

Also reduce `max_box_size` default from 200 to 100 — callout circles are small.

**Commit: "feat: hybrid vector+VLM, batch corrections, OCR filtering"**

---

## Phase 4: Code Quality & Deduplication

### 4A. Extract shared `_value_to_display` function

This function is duplicated identically in `src/local_vlm.py` and `src/vector_extractor.py`.

1. Add it to `src/detector.py` (which already has the shared `CalloutResult` dataclass):
```python
def value_to_display(value: int) -> str:
    """Convert a callout value to its circled Unicode display string."""
    if 1 <= value <= 20:
        return chr(0x2460 + value - 1)
    elif 21 <= value <= 35:
        return chr(0x3251 + value - 21)
    elif 36 <= value <= 50:
        return chr(0x32B1 + value - 36)
    else:
        return str(value)
```

2. Update both `src/local_vlm.py` and `src/vector_extractor.py` to import from `src.detector`:
```python
from src.detector import value_to_display
```

3. Delete the local `_value_to_display` functions from both files.

### 4B. Fix CorrectionStore leaking DB metadata into DeepSeek prompts

In `web/correction_store.py`, the `find_similar()` method returns `dict(row)` which includes `id`, `created_at`, `updated_at`, `numeric_sig`, `normalized` — all of these get passed into the DeepSeek prompt as few-shot examples via `_build_user_prompt()` in `src/api_client.py`.

Fix `find_similar()` to return only the fields that DeepSeek needs:

```python
def _row_to_correction(row: sqlite3.Row) -> dict:
    """Extract only FAI-relevant fields from a DB row."""
    return {
        "id": row["id"],  # keep for dedup tracking
        "raw_text": row["raw_text"],
        "nominal": row["nominal"],
        "tol_plus": row["tol_plus"],
        "tol_minus": row["tol_minus"],
        "cc_sc": row["cc_sc"],
        "description": row["description"],
        "machine": row["machine"],
        "fixture": row["fixture"],
    }
```

Use this in all three tier result collection loops instead of `dict(row)`.

### 4C. Cache PPTX template in `web/export_pptx.py`

The template is loaded from disk on every `generate_pptx()` call. Add module-level caching:

```python
import copy

_template_prs_cache = None

def _get_template() -> Presentation:
    """Load and cache the template presentation."""
    global _template_prs_cache
    if _template_prs_cache is None:
        if not _TEMPLATE_PATH.exists():
            return None
        _template_prs_cache = Presentation(str(_TEMPLATE_PATH))
    # Deep copy so each export gets its own mutable copy
    return copy.deepcopy(_template_prs_cache)
```

Note: `python-pptx` `Presentation` objects are complex — verify that `copy.deepcopy` works correctly. If it doesn't, fall back to re-reading the file but using `io.BytesIO` to cache the raw bytes:

```python
_template_bytes_cache = None

def _get_template_bytes() -> bytes | None:
    global _template_bytes_cache
    if _template_bytes_cache is None:
        if not _TEMPLATE_PATH.exists():
            return None
        _template_bytes_cache = _TEMPLATE_PATH.read_bytes()
    return _template_bytes_cache

def _load_template() -> Presentation | None:
    raw = _get_template_bytes()
    if raw is None:
        return None
    return Presentation(io.BytesIO(raw))
```

### 4D. Optimize annotator color conversions in `src/annotator.py`

The `annotate_image()` function always converts BGR→RGB→PIL→draw→RGB→BGR even when there are no callouts or all callouts have zero-area bboxes.

Add an early return:

```python
def annotate_image(image, callouts):
    annotated = image.copy()

    # Filter to callouts with actual positions
    positioned = [c for c in callouts if not (c.bbox[0] == 0 and c.bbox[1] == 0 and c.bbox[2] == 0 and c.bbox[3] == 0)]

    if not positioned:
        return annotated

    # ... rest of the function (only runs when there are positioned callouts)
```

Also cache the font at module level instead of creating it per call:

```python
_cached_font = None

def _get_font(size=_LABEL_FONT_SIZE):
    global _cached_font
    if _cached_font is not None:
        return _cached_font
    # ... existing font loading logic ...
    _cached_font = font
    return font
```

**Commit: "refactor: deduplicate helpers, clean DB output, cache template & font"**

---

## Phase 5: Robustness Improvements

### 5A. Safer `normalize_dim_text` in `web/text_utils.py`

The leading "0" → "Φ" heuristic (`if result[0] in ("0", "O") and result[1].isdigit()`) is risky for non-dimension text.

Add a guard: only apply this transformation when the text looks like a dimension (has digits and is short):

```python
# Only apply Phi heuristic on short dimension-like strings (not notes/sentences)
if (
    len(result) >= 3
    and len(result) <= 25  # dimension text is short
    and result[0] in ("0", "O")
    and result[1].isdigit()
    and result[1] != "0"
    and not any("\u4e00" <= ch <= "\u9fff" for ch in result)  # no Chinese chars = not a note
):
    result = "\u03a6" + result[1:]
```

### 5B. Make stacked tolerance threshold configurable in `src/vector_extractor.py`

The hardcoded `threshold = 3.5` in both `_grab_dimension_text()` and `_grab_vertical_text()` should adapt to the character height on the page.

At the top of `_grab_dimension_text()`, compute threshold from the actual character heights in the run:

```python
# Adaptive threshold: use 40% of median character height in the run
if raw_run:
    char_heights = [(c["bottom"] - c["top"]) for c in raw_run if c["bottom"] - c["top"] > 0]
    if char_heights:
        median_h = sorted(char_heights)[len(char_heights) // 2]
        threshold = max(2.5, median_h * 0.4)
    else:
        threshold = 3.5
else:
    threshold = 3.5
```

Apply the same pattern in `_grab_vertical_text()` using X-widths instead of heights.

### 5C. Add `__all__` exports to key modules

Add `__all__` to the following files to make the public API explicit:

- `src/detector.py`: `__all__ = ["CalloutResult", "value_to_display"]`
- `web/jobs.py`: `__all__ = ["FileStatus", "CalloutData", "PageData", "FileData", "JobData", "JobStore"]`
- `web/text_utils.py`: `__all__ = ["normalize_dim_text", "format_gdt_frame"]`
- `web/dim_parser.py`: `__all__ = ["DimParsed", "parse_dimension"]`

**Commit: "improve: robustness, adaptive thresholds, explicit exports"**

---

## Final Verification

After all 5 phases are committed, run:

```bash
python -c "
from web.server import app
from web.correction_store import CorrectionStore
from web.processing import process_job
from src.local_vlm import detect_callouts
from src.vector_extractor import extract_callouts_from_vector_pdf
from src.api_client import parse_callouts_batch
from src.detector import value_to_display
print('All imports successful')
"
```

Then summarize:
1. List every file modified and what changed
2. Confirm all 5 commits are clean
3. Flag any issues or uncertainties encountered
