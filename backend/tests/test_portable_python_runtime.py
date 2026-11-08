from __future__ import annotations

import importlib.util
from pathlib import Path


def _load_runtime_builder():
    script_path = Path(__file__).resolve().parents[2] / "scripts" / "portable_python_runtime.py"
    spec = importlib.util.spec_from_file_location("portable_python_runtime", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path: Path, content: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def test_build_portable_python_runtime_excludes_editable_metadata(tmp_path: Path) -> None:
    builder = _load_runtime_builder()

    base_python = tmp_path / "base-python"
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "portable-python"

    for name in (
        "python.exe",
        "pythonw.exe",
        "python3.dll",
        "python312.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
    ):
        _write(base_python / name, name)

    _write(base_python / "DLLs" / "sqlite3.dll", "dll")
    _write(base_python / "Lib" / "os.py", "import sys\n")
    _write(base_python / "Lib" / "encodings" / "__init__.py", "")
    _write(base_python / "Lib" / "site-packages" / "annotated_doc" / "__init__.py", "base copy\n")
    _write(site_packages / "uvicorn" / "__init__.py", "__version__ = 'test'\n")
    _write(site_packages / "fastapi" / "__init__.py", "__version__ = 'test'\n")
    _write(site_packages / "annotated_doc" / "__init__.py", "__version__ = 'venv'\n")
    _write(site_packages / "__editable__.zhifan_backend-0.1.0.pth", "import finder\n")
    _write(site_packages / "__editable___zhifan_backend_0_1_0_finder.py", "MAPPING = {}\n")
    _write(
        site_packages / "zhifan_backend-0.1.0.dist-info" / "direct_url.json",
        '{"url": "file:///D:/zhifan-wt/main-merge/backend"}\n',
    )

    builder.build_portable_python_runtime(
        base_python_dir=base_python,
        source_site_packages_dir=site_packages,
        destination_dir=destination,
    )

    assert (destination / "python.exe").exists()
    assert (destination / "DLLs" / "sqlite3.dll").exists()
    assert (destination / "Lib" / "os.py").exists()
    assert (destination / "Lib" / "site-packages" / "uvicorn" / "__init__.py").exists()
    assert (destination / "Lib" / "site-packages" / "fastapi" / "__init__.py").exists()
    assert (
        destination / "Lib" / "site-packages" / "annotated_doc" / "__init__.py"
    ).read_text(encoding="utf-8") == "__version__ = 'venv'\n"
    assert not (destination / "Lib" / "site-packages" / "__editable__.zhifan_backend-0.1.0.pth").exists()
    assert not (destination / "Lib" / "site-packages" / "__editable___zhifan_backend_0_1_0_finder.py").exists()
    assert not (destination / "Lib" / "site-packages" / "zhifan_backend-0.1.0.dist-info").exists()
