from __future__ import annotations

import argparse
import shutil
from pathlib import Path


ROOT_FILES = {
    "python.exe",
    "pythonw.exe",
    "python3.dll",
    "python312.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
}

ROOT_DIRS = {
    "DLLs",
    "Lib",
    "libs",
}

SKIP_DIR_NAMES = {
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

SKIP_FILE_NAMES = {
    "direct_url.json",
    "desktop-startup.log",
}

SKIP_FILE_SUFFIXES = (
    ".pyc",
    ".pyo",
    ".sqlite3",
    ".sqlite3-shm",
    ".sqlite3-wal",
    ".log",
)


def _reset_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _copy_tree(source: Path, destination: Path) -> None:
    for item in source.iterdir():
        if item.name in SKIP_DIR_NAMES:
            continue
        if item.name in SKIP_FILE_NAMES:
            continue
        if any(item.name.endswith(suffix) for suffix in SKIP_FILE_SUFFIXES):
            continue
        target = destination / item.name
        if item.is_dir():
            shutil.copytree(
                item,
                target,
                ignore=shutil.ignore_patterns(
                    *SKIP_DIR_NAMES,
                    *SKIP_FILE_NAMES,
                    "*.pyc",
                    "*.pyo",
                    "*.sqlite3",
                    "*.sqlite3-shm",
                    "*.sqlite3-wal",
                    "*.log",
                ),
            )
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def _remove_editable_metadata(site_packages_dir: Path) -> None:
    for path in site_packages_dir.iterdir():
        name = path.name
        if name.startswith("__editable__"):
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
            continue
        if name.startswith("zhifan_backend-") and name.endswith(".dist-info"):
            shutil.rmtree(path)

    for direct_url in site_packages_dir.rglob("direct_url.json"):
        if direct_url.is_file():
            direct_url.unlink()


def build_portable_python_runtime(
    *,
    base_python_dir: Path,
    source_site_packages_dir: Path,
    destination_dir: Path,
) -> None:
    base_python_dir = base_python_dir.resolve()
    source_site_packages_dir = source_site_packages_dir.resolve()
    destination_dir = destination_dir.resolve()

    _reset_dir(destination_dir)

    for name in ROOT_FILES:
        source = base_python_dir / name
        if source.exists():
            shutil.copy2(source, destination_dir / name)

    for name in ROOT_DIRS:
        source = base_python_dir / name
        if source.exists():
            _copy_tree(source, destination_dir / name)

    target_site_packages_dir = destination_dir / "Lib" / "site-packages"
    if target_site_packages_dir.exists():
        shutil.rmtree(target_site_packages_dir)
    target_site_packages_dir.mkdir(parents=True, exist_ok=True)
    _copy_tree(source_site_packages_dir, target_site_packages_dir)
    _remove_editable_metadata(target_site_packages_dir)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-python-dir", required=True)
    parser.add_argument("--source-site-packages-dir", required=True)
    parser.add_argument("--destination-dir", required=True)
    args = parser.parse_args()

    build_portable_python_runtime(
        base_python_dir=Path(args.base_python_dir),
        source_site_packages_dir=Path(args.source_site_packages_dir),
        destination_dir=Path(args.destination_dir),
    )


if __name__ == "__main__":
    main()
