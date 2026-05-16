"""
PPTX export: uses the customer template (template.pptx).

Keeps slides 1-2 from the template, then adds new "Summary" slides
with the same 9-column table format, filled with detected callout data.

Table columns:
  序号 | 尺寸编号 | 关键质量特性 | 标称值 | 上公差 | 下公差 | 尺寸说明 | 测量设备 | 治具
"""
from __future__ import annotations

import copy
import io
from pathlib import Path
from typing import TYPE_CHECKING, List, Tuple

from pptx import Presentation
from pptx.util import Pt, Emu
from pptx.enum.text import PP_ALIGN
from pptx.oxml.ns import qn

if TYPE_CHECKING:
    from web.jobs import CalloutData, JobData, JobStore

_TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "TEMPLATE_DIR"
_TEMPLATE_PATH = _TEMPLATE_DIR / "template.pptx"
_ROWS_PER_SLIDE = 10  # data rows per slide (matching template)

# Table column headers — each is (Chinese line, English line),
# matching the template's 2-paragraph-per-cell format exactly.
_HEADERS = [
    ("序号", " Serial No."),
    ("尺寸编号", " FAI No."),
    ("关键质量特性", "CC/SC"),
    ("标称值 ", "Nom"),
    ("上公差", "Tol+"),
    ("下公差", "Tol-"),
    ("尺寸说明 ", "Description"),
    ("测量设备", "Machine"),
    ("治具", "Fixture"),
]



def _set_cell_anchor(cell, anchor: str = "ctr") -> None:
    """Set vertical text anchor on a table cell ('t', 'ctr', 'b')."""
    tcPr = cell._tc.find(qn("a:tcPr"))
    if tcPr is None:
        tcPr = cell._tc.makeelement(qn("a:tcPr"), {})
        cell._tc.insert(0, tcPr)
    tcPr.set("anchor", anchor)


def _collect_callout_rows(
    job: "JobData",
    store: "JobStore",
    approved_only: bool = False,
    file_ids: List[str] | None = None,
) -> List[Tuple[str, "CalloutData"]]:
    """Collect callouts as (file_label, callout) tuples.

    Args:
        file_ids: If provided, only include files with these IDs.
    """
    rows = []
    for f in job.files:
        if file_ids and f.file_id not in file_ids:
            continue
        for p in f.pages:
            for c in p.callouts:
                if c.status == "deleted":
                    continue
                if approved_only and c.status != "approved":
                    continue
                rows.append((p.label, c))
    return rows


def generate_pptx(
    job: "JobData",
    store: "JobStore",
    approved_only: bool = False,
    file_ids: List[str] | None = None,
) -> io.BytesIO:
    """Generate a PPTX using the template file.

    Keeps slides 1-2, removes all others, then adds new slides with
    the callout data in the template's table format.
    """
    # Load template.
    template_path = _TEMPLATE_PATH
    if not template_path.exists():
        # Fallback: generate a simple PPTX without template.
        return _generate_fallback(job, store, approved_only=approved_only)

    prs = Presentation(str(template_path))

    # Get the table slide (slide 3) as reference for formatting.
    ref_slide = prs.slides[2] if len(prs.slides) > 2 else None
    ref_table_shape = None
    ref_header_title_shape = None

    if ref_slide is not None:
        for shape in ref_slide.shapes:
            if shape.has_table:
                ref_table_shape = shape
            if hasattr(shape, "text") and "Summary" in shape.text:
                ref_header_title_shape = shape

    # Remove all slides after slide 2 (keep 1 and 2).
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

    # Collect callout data (filtered by file_ids if specified).
    all_rows = _collect_callout_rows(job, store, approved_only=approved_only, file_ids=file_ids)

    if not all_rows:
        buf = io.BytesIO()
        prs.save(buf)
        buf.seek(0)
        return buf

    # Split into chunks of _ROWS_PER_SLIDE.
    chunks = []
    for i in range(0, len(all_rows), _ROWS_PER_SLIDE):
        chunks.append(all_rows[i : i + _ROWS_PER_SLIDE])

    # Add new slides with tables.
    blank_layout = prs.slide_layouts[6]  # blank layout

    for chunk_idx, chunk in enumerate(chunks):
        slide = prs.slides.add_slide(blank_layout)

        # Table dimensions (from template slide 3).
        table_left = Emu(324277)
        table_top = Emu(1154430)
        table_width = Emu(23801816)
        num_rows = len(chunk) + 1  # +1 for header
        num_cols = 9

        # Estimate row height from template.
        header_height = Emu(1520216)
        data_row_height = Emu(1097915)
        table_height = header_height + data_row_height * len(chunk)

        table_shape = slide.shapes.add_table(
            num_rows, num_cols, table_left, table_top, table_width, table_height
        )
        table = table_shape.table

        # Set column widths (from template).
        col_widths = [2644646, 2643844, 2645118, 2644977, 2644646, 2644646, 2944932, 2547257, 2441750]
        for ci, w in enumerate(col_widths):
            table.columns[ci].width = Emu(w)

        # Header row height.
        table.rows[0].height = header_height

        # Fill header row (2 paragraphs per cell, matching template).
        for ci, (zh_line, en_line) in enumerate(_HEADERS):
            cell = table.cell(0, ci)
            cell.text = ""
            _set_cell_anchor(cell, "ctr")

            # Paragraph 1: Chinese text.
            p0 = cell.text_frame.paragraphs[0]
            p0.text = zh_line
            p0.alignment = PP_ALIGN.CENTER
            for run in p0.runs:
                run.font.name = "微软雅黑 Light"
                run.font.size = Pt(30)
                run.font.bold = True

            # Paragraph 2: English text.
            p1 = cell.text_frame.add_paragraph()
            p1.text = en_line
            p1.alignment = PP_ALIGN.CENTER
            for run in p1.runs:
                run.font.name = "微软雅黑 Light"
                run.font.size = Pt(30)
                run.font.bold = True

        # Fill data rows.
        serial_offset = chunk_idx * _ROWS_PER_SLIDE
        for ri, (file_label, callout) in enumerate(chunk, start=1):
            table.rows[ri].height = data_row_height

            serial = serial_offset + ri

            row_data = [
                str(serial),           # 序号
                str(callout.value),    # 尺寸编号 (FAI No.)
                callout.cc_sc,         # 关键质量特性 CC/SC
                callout.nominal,       # 标称值
                callout.tol_plus,      # 上公差
                callout.tol_minus,     # 下公差
                callout.description,   # 尺寸说明
                callout.machine,       # 测量设备
                callout.fixture,       # 治具
            ]

            for ci, val in enumerate(row_data):
                cell = table.cell(ri, ci)
                cell.text = ""
                _set_cell_anchor(cell, "ctr")
                p = cell.text_frame.paragraphs[0]
                p.text = val
                p.alignment = PP_ALIGN.CENTER
                for run in p.runs:
                    run.font.name = "微软雅黑"
                    run.font.size = Pt(25)

        # Add "Summary" title shape above table.
        txBox = slide.shapes.add_textbox(
            Emu(214740), Emu(0), Emu(2813592), Emu(784830)
        )
        tf = txBox.text_frame
        p = tf.paragraphs[0]
        p.text = "Summary"
        for run in p.runs:
            run.font.name = "微软雅黑"
            run.font.size = Pt(28)
            run.font.bold = True

    buf = io.BytesIO()
    prs.save(buf)
    buf.seek(0)
    return buf


def _generate_fallback(
    job: "JobData", store: "JobStore", approved_only: bool = False
) -> io.BytesIO:
    """Simple PPTX generation when template is not available."""
    prs = Presentation()
    prs.slide_width = Emu(24384000)
    prs.slide_height = Emu(13716000)
    blank_layout = prs.slide_layouts[6]

    all_rows = _collect_callout_rows(job, store, approved_only=approved_only)

    for i in range(0, max(1, len(all_rows)), _ROWS_PER_SLIDE):
        chunk = all_rows[i : i + _ROWS_PER_SLIDE]
        slide = prs.slides.add_slide(blank_layout)

        num_rows = len(chunk) + 1
        table_shape = slide.shapes.add_table(
            num_rows, 9,
            Emu(324277), Emu(1154430),
            Emu(23801816), Emu(1520216 + 1097915 * len(chunk)),
        )
        table = table_shape.table

        for ci, (zh_line, en_line) in enumerate(_HEADERS):
            cell = table.cell(0, ci)
            cell.text = ""
            _set_cell_anchor(cell, "ctr")

            p0 = cell.text_frame.paragraphs[0]
            p0.text = zh_line
            p0.alignment = PP_ALIGN.CENTER
            for run in p0.runs:
                run.font.size = Pt(10)
                run.font.bold = True

            p1 = cell.text_frame.add_paragraph()
            p1.text = en_line
            p1.alignment = PP_ALIGN.CENTER
            for run in p1.runs:
                run.font.size = Pt(10)
                run.font.bold = True

        for ri, (_, callout) in enumerate(chunk, start=1):
            vals = [
                str(i + ri), str(callout.value), callout.cc_sc,
                callout.nominal, callout.tol_plus, callout.tol_minus,
                callout.description, callout.machine, callout.fixture,
            ]
            for ci, v in enumerate(vals):
                cell = table.cell(ri, ci)
                cell.text = v
                for p in cell.text_frame.paragraphs:
                    p.alignment = PP_ALIGN.CENTER
                    for run in p.runs:
                        run.font.size = Pt(10)

    buf = io.BytesIO()
    prs.save(buf)
    buf.seek(0)
    return buf
