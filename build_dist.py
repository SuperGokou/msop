"""
Build the FAI_Parser_v1.0 distribution folder.

Creates a clean, distributable copy of the project with only the files
needed for deployment. Excludes dev files, __pycache__, .git, etc.

Usage:
    python build_dist.py                    # Build to ../FAI_Parser_v1.0/
    python build_dist.py --output D:\dist   # Custom output path
"""
from __future__ import annotations

import argparse
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent

# Files and directories to include in the distribution.
INCLUDE = [
    # Entry points
    "START_APP.bat",
    "setup_portable_env.bat",
    "run_web.py",
    "main.py",
    "download_models.py",

    # Configuration
    "requirements.txt",
    "requirements_locked.txt",
    ".env",

    # Documentation
    "README_QuickStart.txt",
    "README.md",

    # Assets
    "icon.png",
    "lingyiitechlogo.png",

    # Templates
    "TEMPLATE_DIR/",

    # Source code
    "src/",
    "web/",
    "static/",
]

# Patterns to exclude from copied directories.
EXCLUDE_PATTERNS = [
    "__pycache__",
    "*.pyc",
    ".git",
    ".idea",
    ".venv",
    ".miniconda",
    "_cache",
    "*.db",         # Don't ship correction databases
    "node_modules",
    "_setup",
]


def should_exclude(path: Path) -> bool:
    """Check if a path should be excluded."""
    name = path.name
    for pattern in EXCLUDE_PATTERNS:
        if pattern.startswith("*"):
            if name.endswith(pattern[1:]):
                return True
        elif name == pattern:
            return True
    return False


def copy_tree_filtered(src: Path, dst: Path) -> int:
    """Copy directory tree excluding unwanted files. Returns file count."""
    count = 0
    for item in src.iterdir():
        if should_exclude(item):
            continue
        dest_item = dst / item.name
        if item.is_dir():
            dest_item.mkdir(parents=True, exist_ok=True)
            count += copy_tree_filtered(item, dest_item)
        else:
            shutil.copy2(item, dest_item)
            count += 1
    return count


def build(output_dir: Path) -> None:
    """Build the distribution folder."""
    dist_name = "FAI_Parser_v1.0"
    dist_path = output_dir / dist_name

    print(f"Building distribution: {dist_path}")
    print()

    # Clean previous build.
    if dist_path.exists():
        print(f"  Removing previous build ...")
        shutil.rmtree(dist_path)

    dist_path.mkdir(parents=True)

    # Create data directories.
    (dist_path / "data" / "pdf").mkdir(parents=True)
    (dist_path / "data" / "png").mkdir(parents=True)
    (dist_path / "output").mkdir(parents=True)
    (dist_path / "_cache").mkdir(parents=True)
    (dist_path / "_setup").mkdir(parents=True)

    total_files = 0

    for entry in INCLUDE:
        src = PROJECT_ROOT / entry
        dst = dist_path / entry

        if not src.exists():
            print(f"  [SKIP] {entry} (not found)")
            continue

        if src.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
            count = copy_tree_filtered(src, dst)
            print(f"  [DIR]  {entry} ({count} files)")
            total_files += count
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            print(f"  [FILE] {entry}")
            total_files += 1

    # Create placeholder .env if not exists.
    env_file = dist_path / ".env"
    if not env_file.exists():
        env_file.write_text(
            "DEEPSEEK_API_KEY=your_api_key_here\n"
            "\n"
            "# Qwen VL Max API (used when no local GPU)\n"
            "QWEN_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1\n"
            "QWEN_API_KEY=your_qwen_api_key_here\n"
            "QWEN_MODEL_NAME=qwen-vl-max\n"
        )
        print("  [NEW]  .env (placeholder)")

    print()
    print(f"  Distribution built: {dist_path}")
    print(f"  Total files: {total_files}")
    print()
    print(f"  To create a ZIP for distribution:")
    print(f"    Compress {dist_path} into {dist_name}.zip")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build distribution package")
    parser.add_argument(
        "--output",
        type=Path,
        default=PROJECT_ROOT.parent,
        help="Output directory (default: parent of project)",
    )
    args = parser.parse_args()
    build(args.output)


if __name__ == "__main__":
    main()
