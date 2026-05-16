# Blueprint Vision — PPTX Export Upgrade: MSOP Detail Slides

> Paste this into Claude Code. The new template.pptx (MSOP format) should already be in TEMPLATE_DIR, replacing the old one.
> Estimated time: 30-40 minutes.

---

## Context

The `web/export_pptx.py` currently has `generate_pptx()` which generates Summary-only exports. The template.pptx has been replaced with a new MSOP (Measurement Standard Operating Procedure) template that supports both Summary tables AND per-FAI Detail slides.

The existing `_TEMPLATE_PATH` already points to the right file. Do NOT create a new path variable.

The new template has this structure:
- Slide 1: Cover page (title, prepared by)
- Slide 2: Best Practices page
- Slides 3-7: Summary tables (9-column, 10 rows per slide)
- Slides 8+: Detail slides (one per FAI item, 4-column table)

We need to add a new `generate_msop_pptx()` function. Keep `generate_pptx()` as-is for backward compatibility (it still works for Summary-only exports).

---

## Part 1: Spec Formatting & Lighting Rules

Add these two helper functions near the top of `web/export_pptx.py` (after the imports and constants):

```python
def _format_spec(nominal: str, tol_plus: str, tol_minus: str) -> str:
    """Format the specification string for a detail slide.
    
    Examples:
        ("1.5", "+0.05", "-0.05")   → "1.5±0.05"       (symmetric)
        ("0.3", "+0.6", "0")        → "0.3(0,+0.6)"    (asymmetric, one side zero)
        ("39", "0", "-0.2")         → "39(-0.2,0)"      (asymmetric, one side zero)
        ("90°", "+5", "0")          → "90(0,+5)°"       (angle, degree suffix moved)
        ("", "/", "/")              → ""                 (GD&T, no nominal)
        ("Φ46.5", "+0.05", "-0.05") → "∅46.5±0.05"      (diameter)
    """
    if not nominal:
        return ""

    tp = tol_plus.strip()
    tm = tol_minus.strip()

    # GD&T tolerances: just return nominal
    if tp == "/" or tm == "/":
        return nominal

    if not tp and not tm:
        return nominal

    # Separate degree suffix if present (e.g., "90°" → base="90", suffix="°")
    suffix = ""
    base_nom = nominal
    if nominal.endswith("°"):
        base_nom = nominal[:-1]
        suffix = "°"

    # Replace Φ/Phi with ∅ for display
    display_nom = base_nom.replace("Φ", "∅").replace("\u03a6", "∅")

    # Extract numeric parts for comparison
    tp_num = tp.lstrip("+-")
    tm_num = tm.lstrip("+-")

    # Symmetric tolerance: +0.05 / -0.05 → "1.5±0.05"
    if tp_num and tm_num and tp_num == tm_num:
        return f"{display_nom}±{tp_num}{suffix}"

    # Ensure signs are present
    if tp and tp[0] not in ("+", "-"):
        tp = f"+{tp}" if tp != "0" else "0"
    if tm and tm[0] not in ("+", "-") and tm != "0":
        tm = f"-{tm}"

    # Asymmetric: show as "nom(minus,plus)suffix"
    return f"{display_nom}({tm},{tp}){suffix}"


def _get_lighting(machine: str, description: str = "") -> str:
    """Determine lighting setting based on machine and description.
    
    Rules:
        MIC, CA, HG → 自然光 (natural light)
        剖面/OMM    → 表面光 (surface light)
        OMM + diameter/width/length keywords → 底光 (backlight)
        OMM + angle/flatness/concentricity   → 表面光 (surface light)
        OMM default → 底光
    """
    m = machine.strip().upper()

    if m in ("MIC", "CA", "HG"):
        return "灯光设置 : 自然光"

    if "剖面" in machine:
        return "灯光设置 : 表面光"

    if m == "OMM":
        surface_keywords = ["角", "平面度", "同心度", "R角", "膨胀", "位置度"]
        backlight_keywords = ["直径", "外径", "内径", "通孔", "宽度", "宽",
                              "长度", "长", "距离", "孔径"]
        for kw in surface_keywords:
            if kw in description:
                return "灯光设置 : 表面光"
        for kw in backlight_keywords:
            if kw in description:
                return "灯光设置 : 底光"
        return "灯光设置 : 底光"

    return "灯光设置 : 自然光"
```

---

## Part 2: The `generate_msop_pptx()` function

Add this function to `web/export_pptx.py`. You need to add `from pptx.dml.color import RGBColor` to the imports at the top.

```python
def generate_msop_pptx(
    job: "JobData",
    store: "JobStore",
    approved_only: bool = False,
    file_ids: List[str] | None = None,
) -> io.BytesIO:
    """Generate MSOP-format PPTX with Summary + Detail slides.

    Uses template.pptx. Keeps slides 1-2 (cover + best practices),
    generates Summary slides (9-col table, 10 rows each), then one
    Detail slide per callout with measurement instructions.
    """
```

Implementation — do these steps inside the function:

### Step A: Load template & remove slides 3+

```python
template_path = _TEMPLATE_PATH
if not template_path.exists():
    return _generate_fallback(job, store, approved_only=approved_only)

prs = Presentation(str(template_path))

# Remove all slides after slide 2.
R_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
sldIdLst = prs.slides._sldIdLst
to_remove = list(sldIdLst)[2:]
for entry in to_remove:
    rId = entry.get(R_NS + "id")
    if rId:
        try:
            prs.part.drop_rel(rId)
        except Exception:
            pass
    sldIdLst.remove(entry)
```

### Step B: Collect callouts & generate Summary slides

Reuse the existing summary generation logic from `generate_pptx()`. Collect callouts with `_collect_callout_rows()`, chunk into groups of `_ROWS_PER_SLIDE` (10), create 9-column summary tables with the same formatting as the existing function (headers at 30pt bold 微软雅黑 Light, data at 25pt 微软雅黑, center aligned, `_set_cell_anchor(cell, "ctr")`).

Copy the summary slide generation loop from `generate_pptx()` verbatim — same column widths, header/data formatting, "Summary" title shape. This part should NOT change.

### Step C: Generate Detail slides

After all Summary slides, iterate over `all_rows` and generate one Detail slide per callout:

```python
blank_layout = prs.slide_layouts[6]  # blank layout

for _, callout in all_rows:
    slide = prs.slides.add_slide(blank_layout)

    # --- Title text box ---
    txBox = slide.shapes.add_textbox(
        Emu(119380), Emu(0),  # Note: template uses y=-199390 but 0 is safe
        Emu(14408785), Emu(1353820),
    )
    tf = txBox.text_frame
    tf.word_wrap = True

    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.LEFT

    # Run 1: "尺寸测量 " in blue
    run1 = p.add_run()
    run1.text = "尺寸测量 "
    run1.font.name = "微软雅黑 Light"
    run1.font.size = Pt(36)
    run1.font.color.rgb = RGBColor(0x00, 0x28, 0xAA)

    # Run 2: "Measurement" in gray
    run2 = p.add_run()
    run2.text = "Measurement"
    run2.font.name = "微软雅黑 Light"
    run2.font.size = Pt(36)
    run2.font.color.rgb = RGBColor(0x68, 0x70, 0x78)

    # Run 3: "：" in gray
    run3 = p.add_run()
    run3.text = "："
    run3.font.name = "微软雅黑 Light"
    run3.font.size = Pt(36)
    run3.font.color.rgb = RGBColor(0x68, 0x70, 0x78)

    # Run 4: "FAI {N}" in gray
    run4 = p.add_run()
    run4.text = f"FAI {callout.value}"
    run4.font.name = "微软雅黑 Light"
    run4.font.size = Pt(36)
    run4.font.color.rgb = RGBColor(0x68, 0x70, 0x78)

    # --- Detail table (7 rows × 4 columns) ---
    col_widths_detail = [2826236, 6007079, 2660671, 12464565]
    row_heights_detail = [928600, 912310, 928600, 928600, 928600, 928600, 6929767]

    table_shape = slide.shapes.add_table(
        7, 4,
        Emu(202714), Emu(1072665),
        Emu(23958551), Emu(12485077),
    )
    table = table_shape.table

    for ci, w in enumerate(col_widths_detail):
        table.columns[ci].width = Emu(w)
    for ri, h in enumerate(row_heights_detail):
        table.rows[ri].height = Emu(h)

    # Build spec string
    spec = _format_spec(callout.nominal, callout.tol_plus, callout.tol_minus)
    lighting = _get_lighting(callout.machine, callout.description)

    # Row definitions: (chinese_label, english_label, value)
    detail_rows = [
        ("尺寸规格 ", "Specification", spec),
        ("尺寸类型", "Description", callout.description),
        ("测量设备 ", "Machine", callout.machine),
        ("方法", "Method", lighting),
        ("治具", "Fixture", callout.fixture if callout.fixture else "Free"),
        ("基准坐标系 ", "Datum and MCS", "ABC"),
    ]

    LABEL_COLOR = RGBColor(0x00, 0x0A, 0x1E)
    VALUE_COLOR = RGBColor(0x30, 0x54, 0x96)
    FONT_SIZE = Pt(24)

    for ri, (zh_label, en_label, value) in enumerate(detail_rows):
        # Col 0: bilingual label (2 paragraphs)
        cell0 = table.cell(ri, 0)
        cell0.text = ""
        _set_cell_anchor(cell0, "ctr")
        p0 = cell0.text_frame.paragraphs[0]
        p0.alignment = PP_ALIGN.LEFT
        r0 = p0.add_run()
        r0.text = zh_label
        r0.font.name = "微软雅黑 Light"
        r0.font.size = FONT_SIZE
        r0.font.bold = False
        r0.font.color.rgb = LABEL_COLOR

        p1 = cell0.text_frame.add_paragraph()
        p1.alignment = PP_ALIGN.LEFT
        r1 = p1.add_run()
        r1.text = en_label
        r1.font.name = "微软雅黑 Light"
        r1.font.size = FONT_SIZE
        r1.font.bold = False
        r1.font.color.rgb = LABEL_COLOR

        # Col 1: value (blue, centered)
        cell1 = table.cell(ri, 1)
        cell1.text = ""
        _set_cell_anchor(cell1, "ctr")
        pv = cell1.text_frame.paragraphs[0]
        pv.alignment = PP_ALIGN.CENTER
        rv = pv.add_run()
        rv.text = value
        rv.font.name = "微软雅黑 Light"
        rv.font.size = FONT_SIZE
        rv.font.bold = False
        rv.font.color.rgb = VALUE_COLOR

        # Col 2 & 3: empty
        for ci in (2, 3):
            cell = table.cell(ri, ci)
            cell.text = ""
            _set_cell_anchor(cell, "ctr")

    # Row 0 col 2: "测量步骤" / "Measurement steps"
    cell02 = table.cell(0, 2)
    cell02.text = ""
    _set_cell_anchor(cell02, "ctr")
    p_step_zh = cell02.text_frame.paragraphs[0]
    p_step_zh.alignment = PP_ALIGN.LEFT
    r_step_zh = p_step_zh.add_run()
    r_step_zh.text = "测量步骤"
    r_step_zh.font.name = "微软雅黑 Light"
    r_step_zh.font.size = FONT_SIZE
    r_step_zh.font.color.rgb = LABEL_COLOR

    p_step_en = cell02.text_frame.add_paragraph()
    p_step_en.alignment = PP_ALIGN.LEFT
    r_step_en = p_step_en.add_run()
    r_step_en.text = "Measurement steps\u3000"
    r_step_en.font.name = "微软雅黑 Light"
    r_step_en.font.size = FONT_SIZE
    r_step_en.font.color.rgb = LABEL_COLOR

    # Row 6: spacer row (leave empty)
    cell60 = table.cell(6, 0)
    cell60.text = ""
    _set_cell_anchor(cell60, "ctr")

    # --- "图纸要求1:" text box ---
    req_box = slide.shapes.add_textbox(
        Emu(236014), Emu(6710649),
        Emu(2742955), Emu(646331),
    )
    req_p = req_box.text_frame.paragraphs[0]
    req_run = req_p.add_run()
    req_run.text = "图纸要求1:"
    req_run.font.size = Pt(36)
```

### Step D: Save and return

```python
buf = io.BytesIO()
prs.save(buf)
buf.seek(0)
return buf
```

---

## Part 3: API Endpoint

Add to `web/server.py`, right after the existing `export_pptx` endpoint:

```python
@app.post("/api/jobs/{job_id}/export/msop")
async def export_msop(
    job_id: str,
    approved_only: bool = False,
    file_id: str | None = None,
):
    """Generate MSOP-format PPTX with summary + detail slides."""
    from web.export_pptx import generate_msop_pptx

    job = store.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")

    if file_id:
        filtered = [f for f in job.files if f.file_id == file_id]
        if not filtered:
            raise HTTPException(404, "File not found in job")

    buf = generate_msop_pptx(
        job, store,
        approved_only=approved_only,
        file_ids=[file_id] if file_id else None,
    )
    export_name = f"msop_{file_id or job_id}.pptx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": f'attachment; filename="{export_name}"'},
    )
```

---

## Part 4: Testing

Create and run a test script to verify the output:

```python
# Save as test_msop.py in project root, then run: python test_msop.py
from web.jobs import CalloutData, PageData, FileData, JobData, JobStore, FileStatus

store = JobStore()

test_callouts = [
    CalloutData(number="①", value=1, full_text="① 1.5±0.05", bbox=(0,0,0,0),
                cc_sc="SC", nominal="1.5", tol_plus="+0.05", tol_minus="-0.05",
                description="顶盖片厚度", machine="MIC", fixture="Free"),
    CalloutData(number="②", value=2, full_text="② 6.15±0.15", bbox=(0,0,0,0),
                cc_sc="SC", nominal="6.15", tol_plus="+0.15", tol_minus="-0.15",
                description="盖板与下塑胶厚度", machine="CA", fixture="Free"),
    CalloutData(number="④", value=4, full_text="④ Φ46.5±0.05", bbox=(0,0,0,0),
                cc_sc="SC", nominal="Φ46.5", tol_plus="+0.05", tol_minus="-0.05",
                description="顶盖片外部直径", machine="OMM", fixture="Free"),
    CalloutData(number="⑥", value=6, full_text="⑥", bbox=(0,0,0,0),
                cc_sc="SC", nominal="", tol_plus="/", tol_minus="/",
                description="盖板内台阶圆与盖板外形同心度", machine="OMM", fixture="Free"),
    CalloutData(number="⑧", value=8, full_text="⑧", bbox=(0,0,0,0),
                cc_sc="SC", nominal="", tol_plus="/", tol_minus="/",
                description="顶盖片平面度", machine="OMM", fixture="Free"),
    CalloutData(number="㉑", value=21, full_text="㉑ 0.3+0.6/0", bbox=(0,0,0,0),
                cc_sc="SC", nominal="0.3", tol_plus="+0.6", tol_minus="0",
                description="正极柱铆接区双边膨胀量", machine="OMM", fixture="Free"),
    CalloutData(number="㊲", value=37, full_text="㊲ 90°+5/0", bbox=(0,0,0,0),
                cc_sc="/", nominal="90°", tol_plus="+5", tol_minus="0",
                description="顶盖片焊接配合面竖边与顶盖上表面夹角", machine="OMM", fixture="Free"),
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

# Verify
from pptx import Presentation as P
prs = P("test_msop_output.pptx")
print(f"Total slides: {len(prs.slides)}")
for si, slide in enumerate(prs.slides):
    for shape in slide.shapes:
        if shape.has_table and len(shape.table.columns) == 9:
            print(f"  Slide {si+1}: SUMMARY ({len(shape.table.rows)-1} data rows)")
        elif shape.has_table and len(shape.table.columns) == 4:
            spec = shape.table.cell(0, 1).text
            desc = shape.table.cell(1, 1).text
            mach = shape.table.cell(2, 1).text
            light = shape.table.cell(3, 1).text
            print(f"  Slide {si+1}: DETAIL spec={spec} desc={desc} machine={mach} light={light}")
        elif shape.has_text_frame and "FAI" in shape.text_frame.text:
            print(f"  Slide {si+1}: title='{shape.text_frame.text.strip()}'")

# Expected:
# Slide 1-2: template cover + best practices
# Slide 3: SUMMARY (8 data rows)
# Slides 4-11: DETAIL × 8 test callouts
# Verify spec formatting:
#   FAI 1:  "1.5±0.05"
#   FAI 4:  "∅46.5±0.05"
#   FAI 6:  "" (empty, GD&T)
#   FAI 21: "0.3(0,+0.6)"
#   FAI 37: "90(0,+5)°"
#   FAI 39: "39(-0.2,0)"
# Verify lighting:
#   MIC → 自然光, CA → 自然光
#   OMM+直径 → 底光, OMM+平面度 → 表面光, OMM+同心度 → 表面光, OMM+膨胀 → 表面光
```

Run the test, verify the output, then commit.

**Commit: "feat: add MSOP detail slide export (generate_msop_pptx)"**
