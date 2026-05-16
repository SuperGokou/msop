"""
Launch the Blueprint Vision web UI.

Usage:
    python run_web.py              # Start on port 8000
    python run_web.py --port 3000  # Custom port
"""
from __future__ import annotations

import argparse
import threading
import webbrowser

import torch  # Must import before paddlepaddle to avoid DLL conflict
import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Blueprint Vision Web UI")
    parser.add_argument("--host", default="0.0.0.0", help="Bind address")
    parser.add_argument("--port", type=int, default=8000, help="Port number")
    parser.add_argument("--no-browser", action="store_true", help="Don't open browser")
    args = parser.parse_args()

    print("=" * 50)
    print("  LY iTECH - 工程图纸OCR验证工具")
    print(f"  http://localhost:{args.port}")
    print("=" * 50)

    if not args.no_browser:
        threading.Timer(1.5, webbrowser.open, args=(f"http://localhost:{args.port}",)).start()

    uvicorn.run(
        "web.server:app",
        host=args.host,
        port=args.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()
