"""
Model asset downloader for Blueprint Vision.

Downloads required AI models with progress bars. Supports:
  - Ollama VLM model (MiniCPM-V via ollama pull)
  - PaddleOCR models (auto-downloaded on first use)

Usage:
    python download_models.py              # Download all models
    python download_models.py --ollama     # Ollama model only
    python download_models.py --paddle     # PaddleOCR models only
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time


def _print_header(text: str) -> None:
    width = 60
    print()
    print("=" * width)
    print(f"  {text}")
    print("=" * width)
    print()


def _print_step(step: int, total: int, text: str) -> None:
    print(f"  [{step}/{total}] {text}")


def _run_command(cmd: list[str], description: str) -> bool:
    """Run a command and return True on success."""
    print(f"        {description} ...")
    try:
        result = subprocess.run(
            cmd,
            capture_output=False,
            timeout=3600,
        )
        return result.returncode == 0
    except FileNotFoundError:
        print(f"        [ERROR] Command not found: {cmd[0]}")
        return False
    except subprocess.TimeoutExpired:
        print(f"        [ERROR] Timed out after 60 minutes")
        return False


def check_ollama() -> bool:
    """Check if Ollama is installed and accessible."""
    return shutil.which("ollama") is not None


def download_ollama_model(model_name: str) -> bool:
    """Pull an Ollama model."""
    _print_step(1, 2, "Ollama VLM Model")

    if not check_ollama():
        print("        [ERROR] Ollama is not installed.")
        print("        Download from: https://ollama.com/download/windows")
        print("        After installing, re-run this script.")
        return False

    # Check if model already exists
    try:
        result = subprocess.run(
            ["ollama", "list"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if model_name.split("/")[-1] in result.stdout:
            print(f"        [OK] Model '{model_name}' already downloaded.")
            return True
    except Exception:
        pass

    print(f"        Pulling '{model_name}' ...")
    print(f"        This is approximately 4 GB. Please be patient.")
    print()

    return _run_command(
        ["ollama", "pull", model_name],
        f"Downloading {model_name}",
    )


def download_paddle_models() -> bool:
    """Trigger PaddleOCR model download by importing and initializing."""
    _print_step(2, 2, "PaddleOCR Models")

    print("        Initializing PaddleOCR (auto-downloads models) ...")

    try:
        # PaddleOCR downloads models on first import/use
        from paddleocr import PaddleOCR

        ocr = PaddleOCR(
            use_angle_cls=True,
            lang="ch",
            show_log=False,
        )
        print("        [OK] PaddleOCR models ready.")
        return True
    except ImportError:
        print("        [WARNING] PaddleOCR not installed.")
        print("        Run: pip install paddleocr paddlepaddle-gpu")
        return False
    except Exception as e:
        print(f"        [WARNING] PaddleOCR init error: {e}")
        print("        Models may download automatically on first use.")
        return True


def verify_gpu() -> None:
    """Print GPU information."""
    print("  [GPU] ", end="")
    try:
        import torch

        if torch.cuda.is_available():
            name = torch.cuda.get_device_name(0)
            mem = torch.cuda.get_device_properties(0).total_mem / (1024**3)
            print(f"{name} | {mem:.1f} GB VRAM | CUDA {torch.version.cuda}")
        else:
            print("No CUDA GPU detected. Vision features require GPU.")
    except ImportError:
        print("PyTorch not installed. Run START_APP.bat to set up the environment.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Download AI models for Blueprint Vision"
    )
    parser.add_argument(
        "--ollama", action="store_true", help="Download Ollama model only"
    )
    parser.add_argument(
        "--paddle", action="store_true", help="Download PaddleOCR models only"
    )
    args = parser.parse_args()

    download_all = not args.ollama and not args.paddle

    _print_header("Blueprint Vision - Model Downloader")
    verify_gpu()
    print()

    success = True

    if download_all or args.ollama:
        if not download_ollama_model("openbmb/minicpm-v4.5"):
            success = False
        print()

    if download_all or args.paddle:
        if not download_paddle_models():
            success = False
        print()

    if success:
        _print_header("All models ready!")
        print("  You can now run START_APP.bat to launch the application.")
    else:
        _print_header("Some models failed to download")
        print("  Check the errors above and retry.")
        print("  The application may still work in limited mode.")

    print()


if __name__ == "__main__":
    main()
