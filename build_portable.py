"""
Build a fully portable distribution of FAI Parser.

Creates a self-contained package with embedded Python, all dependencies
pre-installed, and PaddleOCR models bundled. No internet or installer
needed on the target machine - just unzip and double-click START.bat.

Usage:
    python build_portable.py                    # Build to ../FAI_Parser_v1.0/
    python build_portable.py --output D:\dist   # Custom output path
    python build_portable.py --zip              # Also create ZIP
"""
from __future__ import annotations

import argparse
import io
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
DIST_NAME = "FAI_Parser_v1.0"
PYTHON_VERSION = "3.10.11"
PYTHON_EMBED_URL = (
    f"https://www.python.org/ftp/python/{PYTHON_VERSION}/"
    f"python-{PYTHON_VERSION}-embed-amd64.zip"
)
PYTHON_EMBED_FILENAME = f"python-{PYTHON_VERSION}-embed-amd64.zip"

# Application files to include
APP_FILES = [
    "run_web.py",
    "main.py",
    "download_models.py",
    "requirements.txt",
    "requirements_locked.txt",
    "README_QuickStart.txt",
    "README.md",
    "icon.png",
    "lingyiitechlogo.png",
]

APP_DIRS = [
    "src",
    "web",
    "static",
    "TEMPLATE_DIR",
]

# Patterns to skip when copying directories
SKIP_PATTERNS = {"__pycache__", ".pyc", ".git", ".idea", "node_modules"}

# Directories to prune ONLY at the top level of each package in site-packages.
# Do NOT prune recursively — some packages (numpy, scipy) have internal
# "tests" directories that contain modules required at runtime.
SITE_PACKAGES_PRUNE_TOPLEVEL = {
    "docs",
    "examples",
    "benchmarks",
}

# Always prune these at any depth (safe to remove everywhere).
SITE_PACKAGES_PRUNE_RECURSIVE = {
    "__pycache__",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _print_phase(n: int, total: int, text: str) -> None:
    print()
    print(f"  [{n}/{total}] {text}")
    print(f"  {'-' * 56}")


def _print_ok(text: str) -> None:
    print(f"        [OK] {text}")


def _print_info(text: str) -> None:
    print(f"        {text}")


def _should_skip(path: Path) -> bool:
    return path.name in SKIP_PATTERNS or path.suffix == ".pyc"


def _copy_tree(
    src: Path,
    dst: Path,
    prune_toplevel: set[str] | None = None,
    prune_recursive: set[str] | None = None,
    _depth: int = 0,
) -> int:
    """Copy directory tree, skipping unwanted patterns. Returns file count.

    prune_toplevel: directories to skip only at depth 0-1 (top-level packages).
    prune_recursive: directories to skip at any depth (e.g. __pycache__).
    """
    count = 0
    for item in src.iterdir():
        if _should_skip(item):
            continue
        if item.is_dir():
            if prune_recursive and item.name in prune_recursive:
                continue
            if prune_toplevel and _depth <= 1 and item.name in prune_toplevel:
                continue
            dest = dst / item.name
            dest.mkdir(parents=True, exist_ok=True)
            count += _copy_tree(
                item, dest, prune_toplevel, prune_recursive, _depth + 1
            )
        else:
            shutil.copy2(item, dst / item.name)
            count += 1
    return count


def _download(url: str, dest: Path) -> None:
    """Download a file with progress indication."""
    _print_info(f"Downloading {dest.name} ...")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req) as resp:
        total = int(resp.headers.get("Content-Length", 0))
        data = resp.read()
    dest.write_bytes(data)
    size_mb = len(data) / 1024 / 1024
    _print_ok(f"Downloaded ({size_mb:.1f} MB)")


def _dir_size_mb(path: Path) -> float:
    total = sum(f.stat().st_size for f in path.rglob("*") if f.is_file())
    return total / 1024 / 1024


# ---------------------------------------------------------------------------
# START.bat content (GBK-encoded for Chinese Windows)
# ---------------------------------------------------------------------------
START_BAT_CONTENT = r"""@echo off
setlocal EnableDelayedExpansion

cd /d "%~dp0"

:: -------------------------------------------------------------------
:: Variables
:: -------------------------------------------------------------------
set "ROOT=%~dp0"
set "ROOT=%ROOT:~0,-1%"
set "PYTHON=%ROOT%\python\python.exe"
set "LOCAL_OLLAMA_MODEL=openbmb/minicpm-v4.5"

title Blueprint Vision - FAI Parser v1.0

cls
echo.
echo   ================================================================
echo.
echo     Blueprint Vision  -  FAI Parser v1.0
echo     LY iTECH
echo.
echo   ================================================================
echo.

:: -------------------------------------------------------------------
:: Sanity check
:: -------------------------------------------------------------------
if not exist "%PYTHON%" (
    echo   [ERROR] python\python.exe not found.
    echo          Package may be corrupted. Please re-extract from ZIP.
    echo.
    pause
    exit /b 1
)

:: -------------------------------------------------------------------
:: GPU detection
:: -------------------------------------------------------------------
set "HAS_GPU=0"
nvidia-smi >nul 2>&1
if not errorlevel 1 (
    set "HAS_GPU=1"
    set "GPU_INFO="
    for /f "tokens=1,2 delims=," %%a in ('nvidia-smi --query-gpu=name^,memory.total --format=csv^,noheader^,nounits 2^>nul') do (
        set "GPU_INFO=%%a | %%b MB"
    )
    if defined GPU_INFO echo   [OK] GPU: !GPU_INFO!
) else (
    echo   [INFO] No NVIDIA GPU detected. Using Qwen VL Max cloud API.
)
echo.

:: -------------------------------------------------------------------
:: Environment variables
:: -------------------------------------------------------------------
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONWARNINGS=ignore::UserWarning"
set "PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True,max_split_size_mb:512"
set "CUDA_VISIBLE_DEVICES=0"

:: Use bundled PaddleOCR models
if exist "%ROOT%\models\paddleocr\whl" (
    set "PADDLEOCR_HOME=%ROOT%\models\paddleocr"
)

:: -------------------------------------------------------------------
:: .env configuration
:: -------------------------------------------------------------------
if not exist "%ROOT%\.env" (
    >"%ROOT%\.env" (
        echo DEEPSEEK_API_KEY=your_api_key_here
        echo.
        echo # Qwen VL Max API ^(used when no local GPU^)
        echo QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
        echo QWEN_API_KEY=your_qwen_api_key_here
        echo QWEN_MODEL_NAME=qwen-vl-max
    )
    echo   [INFO] Created default .env - please set your API keys.
    echo.
)

:: -------------------------------------------------------------------
:: Ollama service (only when GPU is available)
:: -------------------------------------------------------------------
if "!HAS_GPU!"=="0" goto :launch

where ollama >nul 2>&1
if not errorlevel 1 goto :ollama_found
if exist "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" (
    set "PATH=%LOCALAPPDATA%\Programs\Ollama;!PATH!"
    goto :ollama_found
)
echo   [INFO] GPU detected but Ollama not installed.
echo          Install from https://ollama.com for local inference.
echo          Falling back to Qwen VL Max cloud API.
goto :launch

:ollama_found
set "OLLAMA_BASE_URL=http://localhost:11434"
set "OLLAMA_MODEL=%LOCAL_OLLAMA_MODEL%"
echo   [OK] Ollama found. Local inference: %LOCAL_OLLAMA_MODEL%

curl -s -o nul http://localhost:11434/ >nul 2>&1
if not errorlevel 1 (
    echo   [OK] Ollama service running.
    goto :ollama_ready
)

echo   [START] Starting Ollama service ...
start "" ollama serve
timeout /t 3 /nobreak >nul

:ollama_ready
:: Check model availability
ollama list 2>nul | findstr /i "minicpm-v4.5" >nul 2>&1
if not errorlevel 1 goto :launch
echo   [INFO] Model not found. Downloading in background ...
start "" cmd /c "ollama pull %LOCAL_OLLAMA_MODEL%"
goto :launch

:: -------------------------------------------------------------------
:: Launch
:: -------------------------------------------------------------------
:launch
echo.
echo   ================================================================
echo     http://localhost:8000
echo     Press Ctrl+C to stop.
echo   ================================================================
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul && start http://localhost:8000"

"%PYTHON%" run_web.py --no-browser

echo.
echo   Server stopped.
pause
"""


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------
def build(output_dir: Path, create_zip: bool = False) -> Path:
    dist_path = output_dir / DIST_NAME
    cache_dir = PROJECT_ROOT / "_cache"
    cache_dir.mkdir(exist_ok=True)

    venv_site = PROJECT_ROOT / ".venv" / "Lib" / "site-packages"
    paddle_models = Path.home() / ".paddleocr"

    total_phases = 6

    print()
    print("=" * 60)
    print(f"  Building portable distribution: {DIST_NAME}")
    print("=" * 60)

    # Validate prerequisites
    if not venv_site.exists():
        print(f"\n  [ERROR] .venv not found at {venv_site}")
        print("          Run START_APP.bat first to set up the environment.")
        sys.exit(1)

    # Clean previous build
    if dist_path.exists():
        _print_info(f"Removing previous build at {dist_path} ...")
        shutil.rmtree(dist_path)
    dist_path.mkdir(parents=True)

    # ------------------------------------------------------------------
    # Phase 1: Embedded Python
    # ------------------------------------------------------------------
    _print_phase(1, total_phases, "Setting up embedded Python")

    python_dir = dist_path / "python"
    embed_zip = cache_dir / PYTHON_EMBED_FILENAME

    if not embed_zip.exists():
        _download(PYTHON_EMBED_URL, embed_zip)
    else:
        _print_ok(f"Using cached {PYTHON_EMBED_FILENAME}")

    _print_info("Extracting ...")
    with zipfile.ZipFile(embed_zip) as zf:
        zf.extractall(python_dir)

    # Enable site-packages by uncommenting "import site" in ._pth
    pth_files = list(python_dir.glob("python*._pth"))
    if pth_files:
        pth = pth_files[0]
        content = pth.read_text(encoding="utf-8")
        content = content.replace("#import site", "import site")
        # Add ".." so Python can find app modules (web/, src/) in the parent dir
        content = content.replace("\n.\n", "\n.\n..\n")
        pth.write_text(content, encoding="utf-8")
        _print_ok(f"Enabled site-packages in {pth.name}")
    else:
        print("  [WARNING] Could not find ._pth file")

    # Create Lib/site-packages directory
    site_pkg_dst = python_dir / "Lib" / "site-packages"
    site_pkg_dst.mkdir(parents=True, exist_ok=True)

    _print_ok(f"Python {PYTHON_VERSION} embedded ready")

    # ------------------------------------------------------------------
    # Phase 2: Copy site-packages from .venv
    # ------------------------------------------------------------------
    _print_phase(2, total_phases, "Copying Python packages (this may take a few minutes)")

    src_size = _dir_size_mb(venv_site)
    _print_info(f"Source: {venv_site} ({src_size:.0f} MB)")

    count = _copy_tree(
        venv_site,
        site_pkg_dst,
        prune_toplevel=SITE_PACKAGES_PRUNE_TOPLEVEL,
        prune_recursive=SITE_PACKAGES_PRUNE_RECURSIVE,
    )
    dst_size = _dir_size_mb(site_pkg_dst)
    _print_ok(f"Copied {count} files ({dst_size:.0f} MB)")

    # ------------------------------------------------------------------
    # Phase 3: Bundle PaddleOCR models
    # ------------------------------------------------------------------
    _print_phase(3, total_phases, "Bundling PaddleOCR models")

    models_dst = dist_path / "models" / "paddleocr"
    if paddle_models.exists() and (paddle_models / "whl").exists():
        models_dst.mkdir(parents=True, exist_ok=True)
        model_count = _copy_tree(paddle_models, models_dst)
        model_size = _dir_size_mb(models_dst)
        _print_ok(f"Bundled {model_count} model files ({model_size:.0f} MB)")
    else:
        _print_info("PaddleOCR models not found locally. Will download on first use.")

    # ------------------------------------------------------------------
    # Phase 4: Copy application files
    # ------------------------------------------------------------------
    _print_phase(4, total_phases, "Copying application files")

    for fname in APP_FILES:
        src = PROJECT_ROOT / fname
        if src.exists():
            shutil.copy2(src, dist_path / fname)
            _print_ok(fname)
        else:
            _print_info(f"[SKIP] {fname} (not found)")

    for dname in APP_DIRS:
        src = PROJECT_ROOT / dname
        if src.exists():
            dst = dist_path / dname
            dst.mkdir(parents=True, exist_ok=True)
            n = _copy_tree(src, dst)
            _print_ok(f"{dname}/ ({n} files)")

    # Create empty working directories
    for d in ["data/pdf", "data/png", "output/annotated", "output/reports", "_cache"]:
        (dist_path / d).mkdir(parents=True, exist_ok=True)
    _print_ok("Created data/ and output/ directories")

    # Copy .env from project (includes real API keys for customer deployment)
    env_src = PROJECT_ROOT / ".env"
    env_dst = dist_path / ".env"
    if env_src.exists():
        shutil.copy2(env_src, env_dst)
        _print_ok(".env (copied from project)")
    else:
        env_dst.write_text(
            "DEEPSEEK_API_KEY=your_api_key_here\n"
            "\n"
            "# Qwen VL Max API (used when no local GPU)\n"
            "QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1\n"
            "QWEN_API_KEY=your_qwen_api_key_here\n"
            "QWEN_MODEL_NAME=qwen-vl-max\n",
            encoding="utf-8",
        )
        _print_ok(".env (placeholder)")

    # ------------------------------------------------------------------
    # Phase 5: Create launcher scripts
    # ------------------------------------------------------------------
    _print_phase(5, total_phases, "Creating launcher scripts")

    # Write START.bat in GBK encoding (native to Chinese Windows)
    bat_path = dist_path / "START.bat"
    bat_path.write_text(START_BAT_CONTENT, encoding="gbk")
    _print_ok("START.bat (GBK encoded for Chinese Windows)")

    # ------------------------------------------------------------------
    # Phase 6: Create ZIP (optional)
    # ------------------------------------------------------------------
    if create_zip:
        _print_phase(6, total_phases, "Creating ZIP archive")

        zip_path = output_dir / f"{DIST_NAME}.zip"
        if zip_path.exists():
            zip_path.unlink()

        _print_info(f"Compressing to {zip_path.name} ...")
        file_count = 0
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, dirs, files in os.walk(dist_path):
                # Add empty directories
                if not files and not dirs:
                    arcname = (
                        DIST_NAME
                        + "/"
                        + os.path.relpath(root, dist_path).replace(os.sep, "/")
                        + "/"
                    )
                    zf.writestr(arcname, "")

                for f in sorted(files):
                    full = Path(root) / f
                    arcname = (
                        DIST_NAME
                        + "/"
                        + os.path.relpath(full, dist_path).replace(os.sep, "/")
                    )
                    zf.write(full, arcname)
                    file_count += 1

        zip_size = zip_path.stat().st_size / 1024 / 1024
        _print_ok(f"{zip_path.name} ({zip_size:.0f} MB, {file_count} files)")
    else:
        _print_phase(6, total_phases, "ZIP creation skipped (use --zip to enable)")

    # ------------------------------------------------------------------
    # Summary
    # ------------------------------------------------------------------
    total_size = _dir_size_mb(dist_path)
    print()
    print("=" * 60)
    print(f"  Build complete!")
    print(f"  Location:  {dist_path}")
    print(f"  Size:      {total_size:.0f} MB")
    print()
    print(f"  Deployment:")
    print(f"    1. Copy {DIST_NAME}/ (or unzip) to target machine")
    print(f"    2. Edit .env with API keys (Qwen + DeepSeek)")
    print(f"    3. If GPU available: install Ollama from https://ollama.com")
    print(f"    4. Double-click START.bat")
    print("=" * 60)
    print()

    return dist_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build fully portable FAI Parser distribution"
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT.parent,
        help="Output directory (default: parent of project)",
    )
    parser.add_argument(
        "--zip",
        action="store_true",
        help="Also create a ZIP archive",
    )
    args = parser.parse_args()
    build(args.output, create_zip=args.zip)


if __name__ == "__main__":
    main()
