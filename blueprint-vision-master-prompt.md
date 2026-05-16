# Blueprint Vision — Master Optimization Prompt

> Paste this entire file into Claude Code.
> 7 phases, commit after each. Estimated total: 60-90 minutes.
> After each phase: sanity-check imports, then `git commit` with the specified message.

---

## Phase 1: Security & Stability Fixes

### 1A. SQL injection in `web/correction_store.py`

`find_similar()` formats `seen_ids` directly into SQL via `.format()`. Fix ALL three tier queries to use parameterized placeholders:

```python
# BEFORE (dangerous):
"WHERE numeric_sig = ? AND id NOT IN ({})".format(
    ",".join(str(i) for i in seen_ids) if seen_ids else "0"
)

# AFTER (safe):
placeholders = ",".join("?" for _ in seen_ids) if seen_ids else "0"
query = f"SELECT * FROM corrections WHERE numeric_sig = ? AND id NOT IN ({placeholders}) ORDER BY updated_at DESC LIMIT ?"
params = [numeric_sig] + list(seen_ids) + [remaining]
```

When `seen_ids` is empty, use `1=1` instead of `id NOT IN (0)`.

### 1B. Memory leaks in `web/server.py`

**Leak 1: `_jpeg_cache` unbounded.** Cap at 500 entries with a helper:
```python
_JPEG_CACHE_MAX = 500
def _cache_put(key, data):
    if len(_jpeg_cache) >= _JPEG_CACHE_MAX:
        oldest = next(iter(_jpeg_cache))
        del _jpeg_cache[oldest]
    _jpeg_cache[key] = data
```

**Leak 2: `_event_queues` never cleaned.** Add `finally` block in `_generate()`:
```python
def _generate():
    try:
        while True:
            # ... existing ...
    finally:
        _event_queues.pop(job_id, None)
```

**Leak 3: Temp dirs never deleted.** In `web/processing.py` `process_job()`, after the main `for file_idx` loop completes, add cleanup:
```python
# At the end of process_job, after job_done event:
import shutil
for file_data in job.files:
    tmp_dir = str(Path(file_data.temp_path).parent)
    if tmp_dir.startswith(tempfile.gettempdir()):
        shutil.rmtree(tmp_dir, ignore_errors=True)
```

### 1C. Per-chunk DeepSeek fallback in `src/api_client.py`

In `parse_callouts_batch()`, when individual chunks fail, those callouts get empty FAI fields. Fix: when a chunk fails, fall back to `dim_parser` for that chunk:

In the `as_completed` loop, when a future raises `DeepSeekError`:
1. Import `parse_dimension` from `web.dim_parser`
2. For each callout in that chunk, parse with `dim_parser`
3. Build a partial result map with nominal/tol_plus/tol_minus
4. Merge into `combined_map`

### 1D. CorrectionStore leaking DB metadata into DeepSeek prompts

In `web/correction_store.py`, `find_similar()` returns `dict(row)` which includes `id`, `created_at`, `updated_at`, `numeric_sig`, `normalized` — all sent into the DeepSeek prompt.

Add a filter function and use it in all three tier loops:
```python
def _row_to_correction(row):
    return {
        "id": row["id"],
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
Replace all `results.append(dict(row))` with `results.append(_row_to_correction(row))`.

**Commit: "fix: security, memory leaks, per-chunk fallback, clean DB output"**

---

## Phase 2: Vector Extractor Circle Detection Fixes

These fixes target `src/vector_extractor.py` and solve specific failures found on production PDFs where accuracy was only 34%.

### 2A. Smarter circle filtering in `_find_circle_curves()`

The current filter accepts ANY curve with 8+ points and 3-40pt bbox. Production PDFs show callout circles consistently have the SAME point count (e.g., all 77pts, or all 13pts — depends on CAD software). Other small curves (arrowheads, tolerance frame arcs, surface roughness symbols) have different point counts.

Replace the function body with:

```python
def _find_circle_curves(page) -> list:
    """Find callout circles using point-count consensus."""
    curves = page.curves or []
    candidates = []

    for curve in curves:
        pts = curve.get("pts", [])
        if len(pts) < 8:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        w = max(xs) - min(xs)
        h = max(ys) - min(ys)
        if w < 6 or h < 6:       # Min 6pts (was 3 — too small)
            continue
        if w > 30 or h > 30:      # Max 30pts (was 40 — too big)
            continue
        aspect = w / h
        if aspect < 0.75 or aspect > 1.35:  # Tighter (was 0.5-2.0)
            continue
        cx = (min(xs) + max(xs)) / 2
        cy = (min(ys) + max(ys)) / 2
        candidates.append({
            "cx": cx, "cy": cy, "w": w, "h": h,
            "x0": min(xs), "y0": min(ys),
            "x1": max(xs), "y1": max(ys),
            "pts_count": len(pts),
        })

    if not candidates:
        return []

    # Point-count consensus: the most common count is the callout signature.
    # This separates real callout circles from arrowheads, arcs, symbols.
    from collections import Counter
    count_freq = Counter(c["pts_count"] for c in candidates)
    dominant_count, dominant_freq = count_freq.most_common(1)[0]

    # Only use consensus if it's clearly dominant (5+ circles with same count)
    if dominant_freq >= 5:
        filtered = [c for c in candidates if c["pts_count"] == dominant_count]
    else:
        # Fall back: accept all, but prefer circles with 10-20 or 70-85 pts
        # (common callout circle ranges across CAD tools)
        filtered = candidates

    return filtered
```

### 2B. Fix multi-callout digit collision in `_find_digits_in_circles()`

When two callout circles are close together, one circle's search radius can overlap digits from the adjacent circle, creating false multi-digit values like "29" from ② + ⑨.

Add a pre-assignment step at the beginning of the function:

```python
def _find_digits_in_circles(page_chars: list, circles: list) -> list:
    _QTY_SUFFIX = {"-", "*", "\u00d7"}
    results = []

    # PRE-STEP: For each digit, find ALL circles it falls inside.
    # Assign each digit to only its CLOSEST circle.
    digit_ownership = {}  # id(char) -> closest circle index
    
    for ch in page_chars:
        txt = ch.get("text", "")
        if not txt or not txt.isdigit():
            continue
        ch_cx = (ch["x0"] + ch["x1"]) / 2
        ch_cy = (ch["top"] + ch["bottom"]) / 2
        
        best_ci = None
        best_dist = float("inf")
        for ci, circ in enumerate(circles):
            cx, cy = circ["cx"], circ["cy"]
            radius = max(circ["w"], circ["h"]) / 2
            dist = ((ch_cx - cx)**2 + (ch_cy - cy)**2) ** 0.5
            if dist < radius + 2 and dist < best_dist:
                best_dist = dist
                best_ci = ci
        
        if best_ci is not None:
            digit_ownership[id(ch)] = best_ci

    # Now process each circle using only its owned digits.
    for ci, circ in enumerate(circles):
        owned_digits = [ch for ch in page_chars
                       if id(ch) in digit_ownership and digit_ownership[id(ch)] == ci]
        if not owned_digits:
            continue

        owned_digits.sort(key=lambda c: c["x0"])
        value_str = "".join(c["text"] for c in owned_digits)

        try:
            value = int(value_str)
        except ValueError:
            continue

        if value < 1 or value > MAX_CALLOUT_VALUE:
            continue

        # Quantity prefix check (existing logic)
        last_digit = owned_digits[-1]
        is_qty_prefix = False
        for ch in page_chars:
            txt = ch.get("text", "")
            if txt not in _QTY_SUFFIX:
                continue
            gap = ch["x0"] - last_digit["x1"]
            y_diff = abs((ch["top"] + ch["bottom"]) / 2
                        - (last_digit["top"] + last_digit["bottom"]) / 2)
            if 0 <= gap < 3 and y_diff < 3:
                is_qty_prefix = True
                break

        if is_qty_prefix:
            continue

        results.append((circ, value, owned_digits))

    return results
```

### 2C. Filter out technical requirement callouts

Callouts ①-⑤ on page 2 are technical requirements (材质, 外观, 功能), not dimensions. They should be excluded.

In `extract_callouts_from_vector_pdf()`, after the text is grabbed for each callout, add a stronger filter. Update the existing `_is_note_text()` function:

```python
_NOTE_PATTERN = re.compile(
    r"(?:"
    r"材质|外观|功能|要求|重量|全检|台阶面"
    r"|TMD|检验|供应商|标准|规格|备注"
    r"|[：。；，]"
    r"|^\d+\.\s*[\u4e00-\u9fff]"
    r"|^▼"
    r"|▼\d+\."          # "▼1.材质" pattern
    r"|胶带|缠绕|包装"    # Assembly/packaging notes
    r"|泄露|电阻|绝缘"    # Electrical test notes
    r"|收缩|残胶|粘性"    # Adhesive notes
    r")",
    re.UNICODE,
)
```

Also, in the main loop inside `extract_callouts_from_vector_pdf()`, AFTER grabbing dimension text, add this check to skip entire callouts that are clearly notes:

```python
# After dim_text is determined:
# Skip callouts where ALL nearby text is notes/specs (no dimension anywhere)
if not dim_text:
    # Check if there's any dimension-like text near this callout at all
    all_nearby = _grab_dimension_text(text_chars, anchor_x1, anchor_cy, 
                                      y_tolerance=12, max_right_dist=300)
    if all_nearby and _is_note_text(all_nearby):
        # This callout points to notes, not dimensions — skip entirely
        continue
```

### 2D. Density-aware search radius

The default `max_right_dist=200` is too wide for dense drawings. Add neighbor density awareness.

In `extract_callouts_from_vector_pdf()`, before calling text grab functions, compute neighbor density:

```python
# Compute neighbor density for adaptive search radius
all_circle_positions = [(circ["cx"], circ["cy"]) for circ, _, _ in matches]

for circ, value, digit_chars in matches:
    # ... existing code ...
    
    # Adaptive search radius based on neighbor density
    cx, cy = circ["cx"], circ["cy"]
    neighbors = sum(1 for ox, oy in all_circle_positions
                    if (ox, oy) != (cx, cy)
                    and ((ox - cx)**2 + (oy - cy)**2) ** 0.5 < 80)
    
    if neighbors >= 3:
        search_dist = 50
    elif neighbors >= 1:
        search_dist = 80
    else:
        search_dist = 200

    # Pass adaptive radius to text grab
    h_text = _grab_dimension_text(
        text_chars, anchor_x1, anchor_cy,
        max_right_dist=search_dist, max_left_dist=search_dist
    ) or ""
    v_text = _grab_vertical_text(
        text_chars, circ["cx"], circ["y0"], circ["y1"],
        max_dist=search_dist
    ) or ""
```

### 2E. Handle ▽ surface roughness prefix

The ▽ symbol before a number means surface roughness (e.g., ▽82 = Rz 82), not a dimension prefix. In `web/text_utils.py`, the `normalize_dim_text()` function already handles some symbol normalization but doesn't separate ▽ from the following number.

In `web/text_utils.py`, add to the `SURFACE_SYMBOL_MAP` processing section of `normalize_dim_text()`:

```python
# After surface symbol normalization, check for "▽NN" pattern
# where ▽ is attached to a number — this is surface roughness, not a dim prefix.
# Separate it: "▽82" stays as "▽82" but should be handled differently by dim_parser.
# The key insight: ▽ followed by digits WITHOUT decimal point or tolerance
# is almost always a surface roughness callout, not a dimensional nominal.
```

Then in `web/dim_parser.py`, add a special case at the top of `parse_dimension()`:

```python
def parse_dimension(text: str) -> DimParsed:
    s = text.strip()
    if not s:
        return DimParsed("", "", "")

    # Surface roughness: "▽NN" or "▽N.N" without tolerance → nominal only
    # This is a surface finish callout, not a dimensional tolerance.
    m = re.match(r'^[\u25bd\u25bc\u2207](\d+\.?\d*)\s*$', s)
    if m:
        return DimParsed(f"▽{m.group(1)}", "", "")

    # ... rest of existing patterns ...
```

### 2F. Handle "Ⅱ5:1" section view scale

The text `Ⅱ5:1` is a section view designation, not a dimension. In `_score_dim_text()`, add a penalty:

```python
# In _score_dim_text(), add before the return:
# Section view markers (Ⅱ5:1, A-A, etc.) are NOT dimensions
if re.search(r'[ⅠⅡⅢⅣⅤⅥa-zA-Z]\s*\d+:\d+', text):
    score -= 0.5
# Roman numeral section markers
if re.match(r'^[ⅠⅡⅢⅣⅤⅥ]', text):
    score -= 0.3
```

**Commit: "fix: circle detection, digit collision, note filtering, density search, roughness handling"**

---

## Phase 3: Leader Line Text Association

### 3A. Add leader line following to `src/vector_extractor.py`

Create a new function:

```python
def _follow_leader_lines(
    page, circles: list, matches: list, text_chars: list,
) -> tuple[dict[int, str], set[int]]:
    """Follow leader lines from callout circles to find associated text.
    
    Returns:
        (value_to_text, claimed_char_ids): mapping of callout values to text,
        and set of char IDs claimed by leader-line matches.
    """
```

Implementation:

1. **Collect candidate leader lines from `page.lines`:**
   - Filter out drawing geometry lines:
     - Lines spanning > 40% of page width OR height
     - Lines in title block (y > 75% page height AND x > 50% page width)
     - Perfectly horizontal/vertical lines longer than 100pts forming grids
   - Keep remaining as leader candidates

2. **For each matched callout circle, find lines with an endpoint near the circle:**
   - "Near" = endpoint within `(circle_radius + 6)` pts of circle center
   - The OTHER endpoint is the "far point"

3. **Build line chains:**
   - From far point, look for another line whose endpoint is within 3pts
   - Follow chain (max 4 segments)
   - Final far point is the "text anchor"
   - If far point lands inside ANOTHER callout circle, skip (connecting line, not leader)

4. **Grab text at text anchor:**
   - Use `_grab_dimension_text(text_chars, anchor_x, anchor_y, y_tolerance=6, max_right_dist=100, max_left_dist=100)`
   - Also try vertical with tight tolerance
   - Pick highest `_score_dim_text()`

5. **Track claimed characters:**
   - For each successful leader-line match, find which text_chars form the result
   - Add their `id()`s to claimed_char_ids set

Return `(value_to_text_mapping, claimed_char_ids)`.

### 3B. Add 8-direction search with ownership

```python
def _search_with_ownership(
    text_chars: list,
    unmatched: list,  # [(circ, value)] tuples
    claimed_char_ids: set[int],
    all_circle_positions: list,
) -> dict[int, str]:
    """8-direction search with text ownership and density-aware radius."""
```

Implementation:
1. For each unmatched callout, search 8 directions (N, NE, E, SE, S, SW, W, NW)
2. Each direction: ±30° cone, density-adaptive max distance
3. Only consider chars NOT in `claimed_char_ids`
4. Score candidates with `_score_dim_text()`
5. Process most-constrained callouts first (fewest candidates)
6. Winner's chars get added to `claimed_char_ids`

### 3C. Integrate into `extract_callouts_from_vector_pdf()`

Replace the current per-callout text grabbing with the 3-tier system:

```python
# Tier 1: Leader line following
leader_results, claimed = _follow_leader_lines(page, circles, matches, text_chars)

# Tier 2: 8-direction ownership search
unmatched = [(circ, value) for circ, value, _ in matches if value not in leader_results]
all_positions = [(circ["cx"], circ["cy"]) for circ, _, _ in matches]
ownership_results = _search_with_ownership(text_chars, unmatched, claimed, all_positions)

# Tier 3: Existing fallback for anything still unmatched
for circ, value, digit_chars in matches:
    if value in leader_results:
        dim_text = leader_results[value]
    elif value in ownership_results:
        dim_text = ownership_results[value]
    else:
        # existing _grab_dimension_text + _grab_vertical_text fallback
        ...
```

**Commit: "feat: leader-line text association with 3-tier fallback"**

---

## Phase 4: Detection Pipeline Improvements

### 4A. Hybrid vector + VLM mode in `web/processing.py`

After vector extraction, if there are suspicious gaps in the number sequence, run VLM to fill them:

```python
if vector_results is not None and pi < len(vector_results):
    callout_dicts = vector_results[pi]
    pipeline = "vector"

    if callout_dicts and not fast_mode:
        found_values = {cd["number"] for cd in callout_dicts}
        max_val = max(found_values) if found_values else 0
        expected = set(range(1, max_val + 1))
        missing = expected - found_values

        if missing and len(missing) / max(max_val, 1) > 0.3:
            print(f"         Vector found {len(found_values)}/{max_val}, "
                  f"running VLM to fill {len(missing)} gaps...")
            vlm_dicts = _vlm_detect(img)
            for vd in vlm_dicts:
                if vd["number"] not in found_values:
                    callout_dicts.append(vd)
                    found_values.add(vd["number"])
            pipeline = "vector+vlm_hybrid"
```

### 4B. Batch corrections query in `web/correction_store.py`

Add `find_similar_batch()` method that does 3 queries instead of N:

```python
def find_similar_batch(self, texts: List[str], limit: int = 5) -> List[dict]:
    """Find similar corrections for multiple texts in fewer queries."""
    all_normalized = [normalize_dim_text(t) for t in texts]
    all_sigs = [_extract_numeric_sig(n) for n in all_normalized if n]
    all_nominals = [_extract_nominal(n) for n in all_normalized if n]
    
    conn = self._connect()
    try:
        results = []
        seen_ids = set()
        
        # Tier 1: exact matches (one query)
        if all_normalized:
            placeholders = ",".join("?" for _ in all_normalized)
            rows = conn.execute(
                f"SELECT * FROM corrections WHERE normalized IN ({placeholders}) LIMIT ?",
                all_normalized + [limit]
            ).fetchall()
            for row in rows:
                if row["id"] not in seen_ids:
                    results.append(_row_to_correction(row))
                    seen_ids.add(row["id"])
        
        # Tier 2 & 3 similar pattern with IN clauses
        # ... (same pattern for numeric_sig and nominal)
        
        return results[:limit]
    finally:
        conn.close()
```

Update `_enrich_with_deepseek()` to use batch method.

### 4C. Strengthen OCR filter in `src/local_vlm.py`

In `locate_numbers_ocr()`, tighten filters:

```python
# After existing max_box_size filter, add:
aspect = max(w, h) / max(min(w, h), 1)
area = w * h
if aspect > 3.0 or area > 5000:
    continue  # Too rectangular or large — likely dimension text

# Also reduce max_box_size default from 200 to 100
```

**Commit: "feat: hybrid vector+VLM, batch corrections, OCR filtering"**

---

## Phase 5: Code Quality & Deduplication

### 5A. Extract shared `_value_to_display`

Move to `src/detector.py`:
```python
def value_to_display(value: int) -> str:
    if 1 <= value <= 20: return chr(0x2460 + value - 1)
    elif 21 <= value <= 35: return chr(0x3251 + value - 21)
    elif 36 <= value <= 50: return chr(0x32B1 + value - 36)
    else: return str(value)
```
Update imports in `src/local_vlm.py` and `src/vector_extractor.py`, delete local copies.

### 5B. Cache PPTX template bytes in `web/export_pptx.py`

```python
_template_bytes_cache = None

def _load_template() -> "Presentation | None":
    global _template_bytes_cache
    if _template_bytes_cache is None:
        if not _TEMPLATE_PATH.exists():
            return None
        _template_bytes_cache = _TEMPLATE_PATH.read_bytes()
    return Presentation(io.BytesIO(_template_bytes_cache))
```

### 5C. Optimize annotator in `src/annotator.py`

Early return when no positioned callouts; cache font at module level:

```python
_cached_font = None

def annotate_image(image, callouts):
    annotated = image.copy()
    positioned = [c for c in callouts if not (c.bbox[0]==0 and c.bbox[1]==0 and c.bbox[2]==0 and c.bbox[3]==0)]
    if not positioned:
        return annotated
    # ... rest only runs when needed ...
```

### 5D. Add `__all__` exports

- `src/detector.py`: `__all__ = ["CalloutResult", "value_to_display"]`
- `web/jobs.py`: `__all__ = ["FileStatus", "CalloutData", "PageData", "FileData", "JobData", "JobStore"]`
- `web/text_utils.py`: `__all__ = ["normalize_dim_text", "format_gdt_frame"]`
- `web/dim_parser.py`: `__all__ = ["DimParsed", "parse_dimension"]`

**Commit: "refactor: deduplicate helpers, cache template, optimize annotator"**

---

## Phase 6: Robustness Improvements

### 6A. Safer `normalize_dim_text` in `web/text_utils.py`

Guard the leading "0"→"Φ" heuristic:

```python
if (
    len(result) >= 3
    and len(result) <= 25
    and result[0] in ("0", "O")
    and result[1].isdigit()
    and result[1] != "0"
    and not any("\u4e00" <= ch <= "\u9fff" for ch in result)
):
    result = "\u03a6" + result[1:]
```

### 6B. Adaptive stacked tolerance threshold in `src/vector_extractor.py`

In both `_grab_dimension_text()` and `_grab_vertical_text()`, replace hardcoded `threshold = 3.5`:

```python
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

**Commit: "improve: robustness, adaptive thresholds, safer normalization"**

---

## Phase 7: MSOP Detail Slide Export

### 7A. Add helper functions to `web/export_pptx.py`

Add `from pptx.dml.color import RGBColor` to imports, then add these two functions after constants:

```python
def _format_spec(nominal: str, tol_plus: str, tol_minus: str) -> str:
    """Format spec string: symmetric → "1.5±0.05", asymmetric → "39(-0.2,0)"."""
    if not nominal:
        return ""
    tp = tol_plus.strip()
    tm = tol_minus.strip()
    if tp == "/" or tm == "/":
        return nominal
    if not tp and not tm:
        return nominal
    suffix = ""
    base_nom = nominal
    if nominal.endswith("°"):
        base_nom = nominal[:-1]
        suffix = "°"
    display_nom = base_nom.replace("Φ", "∅").replace("\u03a6", "∅")
    tp_num = tp.lstrip("+-")
    tm_num = tm.lstrip("+-")
    if tp_num and tm_num and tp_num == tm_num:
        return f"{display_nom}±{tp_num}{suffix}"
    if tp and tp[0] not in ("+", "-"):
        tp = f"+{tp}" if tp != "0" else "0"
    if tm and tm[0] not in ("+", "-") and tm != "0":
        tm = f"-{tm}"
    return f"{display_nom}({tm},{tp}){suffix}"


def _get_lighting(machine: str, description: str = "") -> str:
    """Determine lighting: MIC/CA/HG→自然光, OMM→底光/表面光 by keyword."""
    m = machine.strip().upper()
    if m in ("MIC", "CA", "HG"):
        return "灯光设置 : 自然光"
    if "剖面" in machine:
        return "灯光设置 : 表面光"
    if m == "OMM":
        surface_kw = ["角", "平面度", "同心度", "R角", "膨胀", "位置度"]
        backlight_kw = ["直径", "外径", "内径", "通孔", "宽度", "宽",
                        "长度", "长", "距离", "孔径"]
        for kw in surface_kw:
            if kw in description:
                return "灯光设置 : 表面光"
        for kw in backlight_kw:
            if kw in description:
                return "灯光设置 : 底光"
        return "灯光设置 : 底光"
    return "灯光设置 : 自然光"
```

### 7B. Add `generate_msop_pptx()` function

Add this function to `web/export_pptx.py`. It uses the EXISTING `_TEMPLATE_PATH` (template.pptx has been replaced with the MSOP template).

The function should:

1. Load template, remove slides after slide 2 (keep cover + best practices)
2. Generate Summary slides — copy the existing summary generation logic from `generate_pptx()` exactly (same 9-col table, same headers, same fonts, same `_ROWS_PER_SLIDE`)
3. Generate Detail slides — one per callout, each with:

**Title text box** at `Emu(119380), Emu(0), Emu(14408785), Emu(1353820)`:
- 4 runs with different colors:
  - "尺寸测量 " → 微软雅黑 Light, 36pt, color `RGBColor(0x00, 0x28, 0xAA)`
  - "Measurement" → 微软雅黑 Light, 36pt, color `RGBColor(0x68, 0x70, 0x78)`
  - "：" → same gray
  - f"FAI {callout.value}" → same gray

**Detail table** 7 rows × 4 columns at `Emu(202714), Emu(1072665), Emu(23958551), Emu(12485077)`:
- Column widths: `[2826236, 6007079, 2660671, 12464565]`
- Row heights: `[928600, 912310, 928600, 928600, 928600, 928600, 6929767]`
- All cells: `_set_cell_anchor(cell, "ctr")`

Row content (col 0 = bilingual label, col 1 = value):

| Row | Chinese label | English label | Value |
|-----|--------------|---------------|-------|
| 0 | "尺寸规格 " | "Specification" | `_format_spec(nominal, tol_plus, tol_minus)` |
| 1 | "尺寸类型" | "Description" | `callout.description` |
| 2 | "测量设备 " | "Machine" | `callout.machine` |
| 3 | "方法" | "Method" | `_get_lighting(callout.machine, callout.description)` |
| 4 | "治具" | "Fixture" | `callout.fixture or "Free"` |
| 5 | "基准坐标系 " | "Datum and MCS" | `"ABC"` |
| 6 | (empty spacer) | | |

- Label font: 微软雅黑 Light, 24pt, color `RGBColor(0x00, 0x0A, 0x1E)`
- Value font: 微软雅黑 Light, 24pt, color `RGBColor(0x30, 0x54, 0x96)`, centered

Row 0 col 2: "测量步骤" / "Measurement steps　" (same label styling)

**"图纸要求1:" text box** at `Emu(236014), Emu(6710649), Emu(2742955), Emu(646331)`, 36pt

4. Save and return `io.BytesIO`

### 7C. Add API endpoint in `web/server.py`

```python
@app.post("/api/jobs/{job_id}/export/msop")
async def export_msop(job_id: str, approved_only: bool = False, file_id: str | None = None):
    """Generate MSOP-format PPTX with summary + detail slides."""
    from web.export_pptx import generate_msop_pptx
    job = store.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    if file_id:
        if not any(f.file_id == file_id for f in job.files):
            raise HTTPException(404, "File not found in job")
    buf = generate_msop_pptx(job, store, approved_only=approved_only,
                              file_ids=[file_id] if file_id else None)
    return StreamingResponse(buf,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": f'attachment; filename="msop_{file_id or job_id}.pptx"'})
```

### 7D. Test

Create and run `test_msop.py`:

```python
from web.jobs import CalloutData, PageData, FileData, JobData, JobStore, FileStatus

store = JobStore()
test_callouts = [
    CalloutData(number="①", value=1, full_text="① 1.5±0.05", bbox=(0,0,0,0),
                cc_sc="SC", nominal="1.5", tol_plus="+0.05", tol_minus="-0.05",
                description="顶盖片厚度", machine="MIC", fixture="Free"),
    CalloutData(number="④", value=4, full_text="④ Φ46.5±0.05", bbox=(0,0,0,0),
                cc_sc="SC", nominal="Φ46.5", tol_plus="+0.05", tol_minus="-0.05",
                description="顶盖片外部直径", machine="OMM", fixture="Free"),
    CalloutData(number="⑥", value=6, full_text="⑥", bbox=(0,0,0,0),
                cc_sc="SC", nominal="", tol_plus="/", tol_minus="/",
                description="盖板内台阶圆与盖板外形同心度", machine="OMM", fixture="Free"),
    CalloutData(number="㉑", value=21, full_text="㉑ 0.3+0.6/0", bbox=(0,0,0,0),
                cc_sc="SC", nominal="0.3", tol_plus="+0.6", tol_minus="0",
                description="正极柱铆接区双边膨胀量", machine="OMM", fixture="Free"),
    CalloutData(number="㊴", value=39, full_text="㊴ 39-0.2/0", bbox=(0,0,0,0),
                cc_sc="/", nominal="39", tol_plus="0", tol_minus="-0.2",
                description="集流盘尾部直径", machine="OMM", fixture="Free"),
]
page = PageData(page_index=0, label="test", width=3000, height=2000,
                callouts=tuple(test_callouts), status=FileStatus.COMPLETED)
file = FileData(file_id="f001", original_name="test.pdf", temp_path="/tmp/t.pdf",
                pages=(page,), status=FileStatus.COMPLETED)
job = JobData(job_id="t001", files=(file,), created_at="2025-01-01", status="completed")
store._jobs["t001"] = job

from web.export_pptx import generate_msop_pptx
buf = generate_msop_pptx(job, store)
with open("test_msop_output.pptx", "wb") as f:
    f.write(buf.read())

from pptx import Presentation
prs = Presentation("test_msop_output.pptx")
print(f"Total slides: {len(prs.slides)}")
for si, slide in enumerate(prs.slides):
    for shape in slide.shapes:
        if shape.has_table and len(shape.table.columns) == 9:
            print(f"  Slide {si+1}: SUMMARY")
        elif shape.has_table and len(shape.table.columns) == 4:
            spec = shape.table.cell(0, 1).text
            light = shape.table.cell(3, 1).text
            print(f"  Slide {si+1}: DETAIL spec={spec} light={light}")
# Expected: "1.5±0.05", "∅46.5±0.05", "", "0.3(0,+0.6)", "39(-0.2,0)"
# Lighting: MIC→自然光, OMM+直径→底光, OMM+同心度→表面光, OMM+膨胀→表面光
```

**Commit: "feat: MSOP detail slide export with spec formatting and lighting rules"**

---

## Final Verification

```bash
python -c "
from web.server import app
from web.correction_store import CorrectionStore
from web.processing import process_job
from src.local_vlm import detect_callouts
from src.vector_extractor import extract_callouts_from_vector_pdf
from src.api_client import parse_callouts_batch
from src.detector import value_to_display
from web.export_pptx import generate_msop_pptx
print('All imports successful')
"
```

Summarize: files modified, commits made, issues encountered.
