"""
Configuration constants for the engineering drawing callout detector.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Load environment variables from .env file.
load_dotenv()

# ---------------------------------------------------------------------------
# Directory paths
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
PNG_DIR = DATA_DIR / "png"
PDF_DIR = DATA_DIR / "pdf"
OUTPUT_DIR = PROJECT_ROOT / "output"
ANNOTATED_DIR = OUTPUT_DIR / "annotated"
REPORTS_DIR = OUTPUT_DIR / "reports"

# ---------------------------------------------------------------------------
# PDF conversion
# ---------------------------------------------------------------------------
PDF_DPI = 300  # Resolution for PDF -> image conversion

# ---------------------------------------------------------------------------
# Detection: circled-number Unicode ranges (Arabic digits only)
# ---------------------------------------------------------------------------
# U+2460..U+2473  -> circled 1..20
# U+3251..U+325F  -> circled 21..35
# U+32B1..U+32BF  -> circled 36..50
# Numbers 51-999 have no Unicode codepoints; VLM returns plain digits.
CIRCLED_NUMBER_RANGES = [
    (0x2460, 0x2473),  # 1-20
    (0x3251, 0x325F),  # 21-35
    (0x32B1, 0x32BF),  # 36-50
]
MAX_CALLOUT_VALUE = 999

# ---------------------------------------------------------------------------
# Annotation drawing
# ---------------------------------------------------------------------------
BOX_COLOR_BGR = (0, 0, 255)   # Red in BGR
BOX_THICKNESS = 3
LABEL_FONT_SCALE = 0.7
LABEL_COLOR_BGR = (0, 0, 255)
LABEL_BG_COLOR_BGR = (255, 255, 255)

# ---------------------------------------------------------------------------
# Proximity grouping
# ---------------------------------------------------------------------------
# Maximum horizontal pixel gap to merge a circled number with adjacent text.
MERGE_X_GAP = 80
# Maximum vertical centre-offset (pixels) to consider two boxes on the same line.
MERGE_Y_TOLERANCE = 30

# ---------------------------------------------------------------------------
# GPU detection
# ---------------------------------------------------------------------------
def _has_gpu() -> bool:
    """Check if a CUDA-capable GPU is available."""
    try:
        import torch
        return torch.cuda.is_available()
    except ImportError:
        return False

HAS_GPU = _has_gpu()

# ---------------------------------------------------------------------------
# Local VLM settings (MiniCPM-V via Ollama, requires GPU)
# ---------------------------------------------------------------------------
LOCAL_VLM_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
LOCAL_VLM_MODEL = os.getenv("OLLAMA_MODEL", "openbmb/minicpm-v4.5")
LOCAL_VLM_API_KEY = os.getenv("OLLAMA_API_KEY", "")
LOCAL_VLM_TIMEOUT = int(os.getenv("OLLAMA_TIMEOUT", "120"))
LOCAL_VLM_MAX_TOKENS = 4096

# ---------------------------------------------------------------------------
# Qwen VL Max API settings (fallback when no GPU)
# ---------------------------------------------------------------------------
QWEN_VLM_BASE_URL = os.getenv("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
QWEN_VLM_API_KEY = os.getenv("QWEN_API_KEY", "")
QWEN_VLM_MODEL = os.getenv("QWEN_MODEL_NAME", "qwen-vl-max")
QWEN_VLM_TIMEOUT = int(os.getenv("QWEN_TIMEOUT", "120"))

LOCAL_VLM_PROMPT = (
    "List every circled number in this engineering drawing.\n"
    "Circled numbers are small circles with a digit inside (1-999).\n"
    "For each one, give the number and the dimension text next to it.\n"
    "\n"
    "Output ONLY a JSON array, nothing else:\n"
    '[{"number": 1, "text": "10.50+0.05/-0.03"}, '
    '{"number": 2, "text": "R5.0"}]\n'
    "\n"
    "Rules:\n"
    "- Two/three digit numbers like 48, 51 are common.\n"
    "- Keep tolerances and symbols exactly as printed.\n"
    "- Ignore title blocks and notes.\n"
    "- Do NOT invent callouts.\n"
    "- Quantity prefixes (2-Phi15, 3*M8) are NOT callouts."
)

# ---------------------------------------------------------------------------
# DeepSeek API settings (text-only structured parsing)
# ---------------------------------------------------------------------------
DEEPSEEK_API_BASE = "https://api.deepseek.com/v1"
DEEPSEEK_MODEL = "deepseek-chat"
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_TIMEOUT = 60
DEEPSEEK_MAX_RETRIES = 3

# ---------------------------------------------------------------------------
# RAG correction store settings
# ---------------------------------------------------------------------------
CORRECTIONS_DB_PATH = PROJECT_ROOT / "data" / "corrections.db"
CORRECTIONS_MAX_EXAMPLES = 5

DEEPSEEK_SYSTEM_PROMPT = (
    "You are an engineering dimension parser for Chinese battery cap "
    "assembly drawings (GB standards). Parse callout dimension text into "
    "structured FAI (First Article Inspection) data.\n"
    "\n"
    "For EACH callout, return:\n"
    '- "number": the callout number (pass through unchanged)\n'
    '- "cc_sc": "/" by default. Use "SC" only if the dimension is clearly '
    "a significant characteristic (key assembly dimensions, sealing "
    "surfaces, critical fits). Use \"CC\" only for safety-critical "
    "dimensions. When unsure, use \"/\".\n"
    '- "nominal": the nominal value. Keep prefixes like Phi, R, M, C. '
    "For geometric tolerances (flatness, concentricity, coaxiality, "
    'perpendicularity, parallelism, runout), leave nominal as "".\n'
    '- "tol_plus": upper tolerance with "+" prefix (e.g. "+0.05"). '
    "For geometric tolerances (flatness, concentricity etc.), "
    'use "/" instead.\n'
    '- "tol_minus": lower tolerance with "-" prefix (e.g. "-0.05"). '
    'For geometric tolerances, use "/" instead.\n'
    '- "description": specific Chinese description of WHAT the dimension '
    "measures on the part (e.g. "
    '"顶盖片厚度", "盖板外径", "注液孔直径", "端子平面度", '
    '"下塑胶与顶盖片同心度"). Be specific to the feature, not generic.\n'
    '- "machine": measurement equipment abbreviation. MUST use these '
    "codes:\n"
    "    MIC = Micrometer (for thickness, small precise dims)\n"
    "    CA  = Caliper (for general length/width)\n"
    "    HG  = Height Gauge (for height/depth/step measurements)\n"
    "    OMM = Optical Measuring Machine (for diameters, positions, "
    "GD&T, most dimensions)\n"
    '- "fixture": "Free" (default for most dims)\n'
    "\n"
    "When tolerances are not explicitly stated, apply GB/T 1804-f:\n"
    "  0.5-6mm: +/-0.05, 6-30mm: +/-0.10, 30-120mm: +/-0.15, "
    "120-400mm: +/-0.20\n"
    "\n"
    "Output ONLY a JSON array, same order as input."
)
