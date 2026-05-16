"""
HTML report generator: creates side-by-side view of annotated drawings
with extracted callout text.
"""
import base64
from pathlib import Path
from typing import List

import cv2
import numpy as np

from src.config import REPORTS_DIR
from src.detector import CalloutResult


def _image_to_base64(image: np.ndarray) -> str:
    """Encode a BGR image as a base64 PNG data-URI string."""
    _, buf = cv2.imencode(".png", image)
    b64 = base64.b64encode(buf.tobytes()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _escape_html(text: str) -> str:
    """Minimal HTML escaping."""
    return (
        text
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# ---------------------------------------------------------------------------
# HTML template
# ---------------------------------------------------------------------------

_PAGE_TEMPLATE = """\
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{ font-family: "Segoe UI", "Microsoft YaHei", sans-serif; background: #f5f5f5; }}
  .header {{
    background: #1a1a2e; color: #fff; padding: 16px 24px;
    font-size: 18px; font-weight: 600;
  }}
  .container {{
    display: flex; height: calc(100vh - 56px); gap: 0;
  }}
  .image-panel {{
    flex: 0 0 65%; overflow: auto; background: #e8e8e8;
    display: flex; align-items: flex-start; justify-content: center;
    padding: 12px; position: relative;
  }}
  .image-panel img {{
    max-width: 100%; height: auto; cursor: zoom-in;
    transition: transform 0.2s ease;
    transform-origin: top left;
  }}
  .image-panel img.zoomed {{
    max-width: none; cursor: zoom-out;
  }}
  .text-panel {{
    flex: 0 0 35%; overflow-y: auto; background: #fff;
    border-left: 2px solid #ddd; padding: 20px 24px;
  }}
  .text-panel h2 {{
    font-size: 16px; color: #333; margin-bottom: 16px;
    padding-bottom: 8px; border-bottom: 2px solid #e74c3c;
  }}
  .callout-list {{ list-style: none; }}
  .callout-list li {{
    padding: 10px 12px; margin-bottom: 8px;
    background: #fafafa; border-left: 4px solid #e74c3c;
    border-radius: 4px; font-size: 15px;
    font-family: "Consolas", "Source Code Pro", monospace;
    word-break: break-all;
  }}
  .callout-list li .num {{
    color: #e74c3c; font-weight: 700; margin-right: 6px;
  }}
  .empty-msg {{
    color: #999; font-style: italic; padding: 20px 0;
  }}
  .stats {{
    margin-top: 16px; padding-top: 12px; border-top: 1px solid #eee;
    font-size: 13px; color: #888;
  }}
</style>
</head>
<body>
<div class="header">{title}</div>
<div class="container">
  <div class="image-panel">
    <img id="drawing" src="{image_src}" alt="Annotated drawing"
         onclick="this.classList.toggle('zoomed')">
  </div>
  <div class="text-panel">
    <h2>Detected Callouts ({count})</h2>
    {callout_html}
    <div class="stats">
      Source: {source_name}
    </div>
  </div>
</div>
</body>
</html>
"""

_INDEX_TEMPLATE = """\
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Drawing Callout Reports</title>
<style>
  * {{ margin: 0; padding: 0; box-sizing: border-box; }}
  body {{
    font-family: "Segoe UI", "Microsoft YaHei", sans-serif;
    background: #f5f5f5; padding: 40px;
  }}
  h1 {{ color: #1a1a2e; margin-bottom: 24px; }}
  .card-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
    gap: 20px;
  }}
  .card {{
    background: #fff; border-radius: 8px; overflow: hidden;
    box-shadow: 0 2px 8px rgba(0,0,0,0.1);
    transition: transform 0.15s;
  }}
  .card:hover {{ transform: translateY(-3px); }}
  .card a {{ text-decoration: none; color: inherit; display: block; }}
  .card-thumb {{
    width: 100%; height: 200px; object-fit: cover;
    background: #e8e8e8;
  }}
  .card-body {{ padding: 16px; }}
  .card-body h3 {{ font-size: 15px; color: #333; margin-bottom: 6px; }}
  .card-body p {{ font-size: 13px; color: #888; }}
</style>
</head>
<body>
<h1>Drawing Callout Reports</h1>
<div class="card-grid">
{cards_html}
</div>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def generate_report(
    label: str,
    annotated_image: np.ndarray,
    callouts: List[CalloutResult],
    output_dir: Path = REPORTS_DIR,
) -> Path:
    """
    Generate an HTML report for a single drawing.

    Returns the path to the generated HTML file.
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    image_src = _image_to_base64(annotated_image)

    if callouts:
        items = []
        for c in callouts:
            escaped = _escape_html(c.full_text)
            items.append(
                f'<li><span class="num">{_escape_html(c.number)}</span>'
                f'{escaped}</li>'
            )
        callout_html = f'<ul class="callout-list">{"".join(items)}</ul>'
    else:
        callout_html = '<p class="empty-msg">No circled-number callouts detected.</p>'

    html = _PAGE_TEMPLATE.format(
        title=_escape_html(label),
        image_src=image_src,
        count=len(callouts),
        callout_html=callout_html,
        source_name=_escape_html(label),
    )

    safe_name = label.replace(" ", "_").replace("/", "_")
    out_path = output_dir / f"{safe_name}.html"
    out_path.write_text(html, encoding="utf-8")
    return out_path


def generate_index(
    entries: List[dict],
    output_dir: Path = REPORTS_DIR,
) -> Path:
    """
    Generate an index.html listing all reports.

    Args:
        entries: list of dicts with keys: label, report_path, thumb_b64, count.
    """
    output_dir.mkdir(parents=True, exist_ok=True)

    cards = []
    for entry in entries:
        rel_path = Path(entry["report_path"]).name
        cards.append(
            f'<div class="card"><a href="{rel_path}">'
            f'<img class="card-thumb" src="{entry["thumb_b64"]}" alt="{_escape_html(entry["label"])}">'
            f'<div class="card-body">'
            f'<h3>{_escape_html(entry["label"])}</h3>'
            f'<p>{entry["count"]} callout(s) detected</p>'
            f'</div></a></div>'
        )

    html = _INDEX_TEMPLATE.format(cards_html="\n".join(cards))
    out_path = output_dir / "index.html"
    out_path.write_text(html, encoding="utf-8")
    return out_path


def make_thumbnail_b64(image: np.ndarray, width: int = 400) -> str:
    """Resize image to a thumbnail and return base64 data-URI."""
    h, w = image.shape[:2]
    scale = width / w
    new_h = int(h * scale)
    thumb = cv2.resize(image, (width, new_h), interpolation=cv2.INTER_AREA)
    return _image_to_base64(thumb)
