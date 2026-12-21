from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
import sys
from types import ModuleType

import pytest


def _load_script(name: str):
    script_path = Path(__file__).resolve().parents[2] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write(path: Path, content: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def _write_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)


def _pe_image(machine: int, payload: bytes = b"") -> bytes:
    """Smallest byte string that parses as a PE image with ``machine``."""
    pe_offset = 0x40
    image = bytearray(pe_offset)
    image[:2] = b"MZ"
    image[0x3C:0x40] = pe_offset.to_bytes(4, "little")
    image += b"PE\x00\x00"
    image += machine.to_bytes(2, "little")
    image += b"\x00" * 18
    return bytes(image) + payload


def _write_vc_runtime(directory: Path, machine: int = 0x8664) -> Path:
    builder = _load_script("portable_python_runtime")
    for name in builder.VC_RUNTIME_DLLS:
        _write_bytes(
            directory / name,
            _pe_image(machine, f"{name}:{machine:04x}".encode("ascii")),
        )
    return directory


def test_build_portable_python_runtime_excludes_editable_metadata(tmp_path: Path) -> None:
    builder = _load_script("portable_python_runtime")

    base_python = tmp_path / "base-python"
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "portable-python"
    vc_runtime = _write_vc_runtime(tmp_path / "vc-runtime")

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
        vc_runtime_dir=vc_runtime,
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


def test_precompiles_only_imported_portable_runtime_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    precompile = _load_script("precompile_portable_startup")
    runtime_lib = tmp_path / "Lib"
    loaded = runtime_lib / "site-packages" / "loaded.py"
    unused = runtime_lib / "site-packages" / "unused.py"
    outside = tmp_path / "outside.py"
    for source in (loaded, unused, outside):
        _write(source, "value = 1\n")
    for source in (loaded, outside):
        module = ModuleType(source.stem)
        module.__file__ = str(source)
        monkeypatch.setitem(sys.modules, source.stem, module)

    assert precompile.compile_runtime_modules(runtime_lib) == 1
    cache = Path(importlib.util.cache_from_source(str(loaded)))
    header = cache.read_bytes()[:16]
    assert int.from_bytes(header[4:8], "little") == 3  # Checked-hash mode.
    assert header[8:16] == importlib.util.source_hash(loaded.read_bytes())
    for source in (unused, outside):
        assert not Path(importlib.util.cache_from_source(str(source))).exists()


def _write_record(dist_info: Path, paths: tuple[str, ...]) -> None:
    _write(dist_info / "RECORD", "".join(f"{path},,\n" for path in paths))


def _stage_base_python(base_python: Path) -> None:
    for name in (
        "python.exe",
        "pythonw.exe",
        "python3.dll",
        "python312.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
    ):
        _write(base_python / name, name)
    _write(base_python / "Lib" / "os.py", "import sys\n")
    _write(base_python / "Lib" / "test" / "test_os.py", "")
    _write(base_python / "Lib" / "ensurepip" / "__init__.py", "")
    _write(base_python / "Lib" / "site-packages" / "annotated_doc" / "__init__.py", "")
    for keep_dll in ("sqlite3.dll", "_ssl.pyd", "_wmi.pyd", "libcrypto-3.dll"):
        _write(base_python / "DLLs" / keep_dll, "dll")
    for drop_dll in ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "_testbuffer.pyd", "_msi.pyd"):
        _write(base_python / "DLLs" / drop_dll, "dll")


def test_build_portable_python_runtime_prunes_distributions_outside_the_closure(
    tmp_path: Path,
) -> None:
    builder = _load_script("portable_python_runtime")
    base_python = tmp_path / "base-python"
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "portable-python"
    _stage_base_python(base_python)
    vc_runtime = _write_vc_runtime(tmp_path / "vc-runtime")

    _write(site_packages / "pymupdf" / "__init__.py", "kept\n")
    _write_record(
        site_packages / "pymupdf-1.27.2.3.dist-info", ("pymupdf/__init__.py",)
    )
    _write(site_packages / "polars" / "__init__.py", "pollution\n")
    _write_record(site_packages / "polars-1.9.0.dist-info", ("polars/__init__.py",))
    _write(site_packages / "~otebook" / "notebook.py", "corrupt\n")
    _write(site_packages / "README.txt", "leftover\n")

    builder.build_portable_python_runtime(
        base_python_dir=base_python,
        source_site_packages_dir=site_packages,
        destination_dir=destination,
        vc_runtime_dir=vc_runtime,
    )

    staged = destination / "Lib" / "site-packages"
    assert (staged / "pymupdf" / "__init__.py").exists()
    assert (staged / "pymupdf-1.27.2.3.dist-info" / "RECORD").exists()
    assert not (staged / "polars").exists()
    assert not (staged / "polars-1.9.0.dist-info").exists()
    assert not (staged / "~otebook").exists()
    assert not (staged / "README.txt").exists()

    assert (destination / "Lib" / "os.py").exists()
    assert not (destination / "Lib" / "test").exists()
    assert not (destination / "Lib" / "ensurepip").exists()
    assert (destination / "DLLs" / "sqlite3.dll").exists()
    assert (destination / "DLLs" / "_ssl.pyd").exists()
    assert (destination / "DLLs" / "_wmi.pyd").exists()
    assert (destination / "DLLs" / "libcrypto-3.dll").exists()
    for drop_dll in ("_tkinter.pyd", "tcl86t.dll", "tk86t.dll", "_testbuffer.pyd", "_msi.pyd"):
        assert not (destination / "DLLs" / drop_dll).exists()


def test_plan_keeps_files_a_kept_distribution_shares_with_an_excluded_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = _load_script("portable_python_runtime")
    monkeypatch.setattr(
        builder,
        "_EXCLUDED_DISTRIBUTION_GROUPS",
        {"test-group": ("test reason", ("scipy",))},
    )
    site_packages = tmp_path / "site-packages"
    _write(site_packages / "scipy" / "own.py", "")
    _write(site_packages / "scipy" / "shared.py", "")
    _write_record(
        site_packages / "scipy-1.18.1.dist-info", ("scipy/own.py", "scipy/shared.py")
    )
    _write(site_packages / "pymupdf" / "__init__.py", "")
    _write_record(
        site_packages / "pymupdf-1.27.2.3.dist-info",
        ("pymupdf/__init__.py", "scipy/shared.py"),
    )

    plan = builder.plan_site_packages_prune(site_packages)

    assert plan.shared_top_level == ("scipy",)
    assert "scipy/own.py" in plan.skip_paths
    assert "scipy" not in plan.skip_paths
    assert "scipy/shared.py" not in plan.skip_paths


def test_plan_reports_exclusions_the_build_environment_does_not_have(
    tmp_path: Path,
) -> None:
    builder = _load_script("portable_python_runtime")
    site_packages = tmp_path / "site-packages"
    _write(site_packages / "pymupdf" / "__init__.py", "")
    _write_record(site_packages / "pymupdf-1.27.2.3.dist-info", ("pymupdf/__init__.py",))

    plan = builder.plan_site_packages_prune(site_packages)

    assert plan.kept == ("pymupdf",)
    assert plan.excluded == ()
    assert "polars" in plan.not_installed
    assert plan.skip_paths == frozenset()


def test_empty_group_table_restores_the_whole_site_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = _load_script("portable_python_runtime")
    monkeypatch.setattr(builder, "_EXCLUDED_DISTRIBUTION_GROUPS", {})
    base_python = tmp_path / "base-python"
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "portable-python"
    _stage_base_python(base_python)
    vc_runtime = _write_vc_runtime(tmp_path / "vc-runtime")
    _write(site_packages / "scipy" / "__init__.py", "")
    _write_record(site_packages / "scipy-1.18.1.dist-info", ("scipy/__init__.py",))
    _write(site_packages / "~otebook" / "notebook.py", "")

    builder.build_portable_python_runtime(
        base_python_dir=base_python,
        source_site_packages_dir=site_packages,
        destination_dir=destination,
        vc_runtime_dir=vc_runtime,
    )

    staged = destination / "Lib" / "site-packages"
    assert (staged / "scipy" / "__init__.py").exists()
    assert (staged / "~otebook" / "notebook.py").exists()
    # The library and DLL tables are separate rollback switches of their own.
    assert not (destination / "Lib" / "test").exists()
    assert not (destination / "DLLs" / "_tkinter.pyd").exists()


def test_exclusions_never_name_a_runtime_dependency() -> None:
    builder = _load_script("portable_python_runtime")
    pyproject = Path(__file__).resolve().parents[1] / "pyproject.toml"
    declared = _runtime_distributions(pyproject.read_text(encoding="utf-8"))

    assert declared  # the parse itself must not silently pass
    excluded = builder._excluded_distribution_reasons()
    assert sorted(declared & set(excluded)) == []


def _runtime_distributions(pyproject_text: str) -> set[str]:
    """``[project].dependencies`` only: dev extras are pruned on purpose."""
    import re
    import tomllib

    document = tomllib.loads(pyproject_text)
    requirements = list(document["project"]["dependencies"])
    names = set()
    for requirement in requirements:
        match = re.match(r"^[A-Za-z0-9._-]+", requirement)
        assert match is not None, requirement
        names.add(re.sub(r"[-_.]+", "-", match.group(0)).lower())
    return names


def test_build_portable_python_runtime_stages_vc_runtime_dlls(
    tmp_path: Path,
) -> None:
    builder = _load_script("portable_python_runtime")
    base_python = tmp_path / "base-python"
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "portable-python"
    _stage_base_python(base_python)
    _write(base_python / "msvcp140.dll", "stale from base python\n")
    _write(site_packages / "pymupdf" / "__init__.py", "kept\n")
    _write_record(
        site_packages / "pymupdf-1.27.2.3.dist-info", ("pymupdf/__init__.py",)
    )
    vc_runtime = tmp_path / "Microsoft.VC143.CRT"
    for name in builder.VC_RUNTIME_DLLS:
        _write_bytes(
            vc_runtime / name.upper(),
            _pe_image(0x8664, f"redist:{name}".encode("ascii")),
        )

    builder.build_portable_python_runtime(
        base_python_dir=base_python,
        source_site_packages_dir=site_packages,
        destination_dir=destination,
        vc_runtime_dir=vc_runtime,
    )

    assert "msvcp140.dll" in builder.VC_RUNTIME_DLLS
    for name in builder.VC_RUNTIME_DLLS:
        staged = destination / name
        assert staged.is_file(), name
        assert staged.read_bytes() == _pe_image(
            0x8664, f"redist:{name}".encode("ascii")
        )
    assert builder.missing_vc_runtime_dlls(destination) == ()
    assert builder.vc_runtime_architecture_problems(destination) == ()
    assert builder.missing_vc_runtime_dlls(destination / "DLLs")


def test_build_portable_python_runtime_fails_closed_without_vc_runtime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = _load_script("portable_python_runtime")
    monkeypatch.setattr(builder, "_windows_vc_redist_candidates", lambda: ())
    base_python = tmp_path / "base-python"
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "portable-python"
    _stage_base_python(base_python)
    _write(site_packages / "pymupdf" / "__init__.py", "kept\n")
    _write_record(
        site_packages / "pymupdf-1.27.2.3.dist-info", ("pymupdf/__init__.py",)
    )

    with pytest.raises(RuntimeError) as error:
        builder.build_portable_python_runtime(
            base_python_dir=base_python,
            source_site_packages_dir=site_packages,
            destination_dir=destination,
        )

    message = str(error.value)
    assert "msvcp140.dll" in message
    assert "--vc-runtime-dir" in message
    assert not destination.exists()


def test_explicit_vc_runtime_dir_missing_a_dll_fails_closed(
    tmp_path: Path,
) -> None:
    builder = _load_script("portable_python_runtime")
    base_python = tmp_path / "base-python"
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "portable-python"
    _stage_base_python(base_python)
    _write(site_packages / "pymupdf" / "__init__.py", "kept\n")
    _write_record(
        site_packages / "pymupdf-1.27.2.3.dist-info", ("pymupdf/__init__.py",)
    )
    vc_runtime = _write_vc_runtime(tmp_path / "vc-runtime")
    (vc_runtime / "msvcp140_atomic_wait.dll").unlink()

    with pytest.raises(RuntimeError) as error:
        builder.build_portable_python_runtime(
            base_python_dir=base_python,
            source_site_packages_dir=site_packages,
            destination_dir=destination,
            vc_runtime_dir=vc_runtime,
        )

    assert "msvcp140_atomic_wait.dll" in str(error.value)
    assert not destination.exists()


def test_vc_runtime_dlls_accepts_a_complete_base_python_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = _load_script("portable_python_runtime")
    monkeypatch.setattr(builder, "_windows_vc_redist_candidates", lambda: ())
    base_python = tmp_path / "base-python"
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "portable-python"
    _stage_base_python(base_python)
    _write_vc_runtime(base_python)
    _write(site_packages / "pymupdf" / "__init__.py", "kept\n")
    _write_record(
        site_packages / "pymupdf-1.27.2.3.dist-info", ("pymupdf/__init__.py",)
    )

    builder.build_portable_python_runtime(
        base_python_dir=base_python,
        source_site_packages_dir=site_packages,
        destination_dir=destination,
    )

    assert builder.missing_vc_runtime_dlls(destination) == ()


def test_vc_runtime_check_cli_reports_missing_dlls(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[2] / "scripts" / "portable_python_runtime.py"
    runtime_dir = _write_vc_runtime(tmp_path / "portable-python")

    ok = subprocess.run(
        [sys.executable, str(script), "--check-vc-runtime", str(runtime_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok.returncode == 0, ok.stderr

    (runtime_dir / "msvcp140.dll").unlink()
    failed = subprocess.run(
        [sys.executable, str(script), "--check-vc-runtime", str(runtime_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert failed.returncode == 1
    assert "msvcp140.dll" in failed.stderr
    assert "--vc-runtime-dir" in failed.stderr


def test_vc_runtime_check_cli_reports_wrong_architecture(tmp_path: Path) -> None:
    script = Path(__file__).resolve().parents[2] / "scripts" / "portable_python_runtime.py"
    runtime_dir = _write_vc_runtime(tmp_path / "portable-python", machine=0xAA64)

    failed = subprocess.run(
        [sys.executable, str(script), "--check-vc-runtime", str(runtime_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert failed.returncode == 1
    assert "ARM64" in failed.stderr
    assert "expected AMD64 (0x8664)" in failed.stderr
    assert "--vc-runtime-dir" in failed.stderr


def test_explicit_vc_runtime_dir_rejects_x86_and_arm64_dlls(
    tmp_path: Path,
) -> None:
    builder = _load_script("portable_python_runtime")
    base_python = tmp_path / "base-python"
    site_packages = tmp_path / "site-packages"
    _stage_base_python(base_python)
    _write(site_packages / "pymupdf" / "__init__.py", "kept\n")
    _write_record(
        site_packages / "pymupdf-1.27.2.3.dist-info", ("pymupdf/__init__.py",)
    )

    for machine, label in ((0x014C, "x86 (I386)"), (0xAA64, "ARM64")):
        vc_runtime = _write_vc_runtime(
            tmp_path / f"vc-runtime-{machine:04x}", machine=machine
        )
        destination = tmp_path / f"portable-python-{machine:04x}"

        with pytest.raises(RuntimeError) as error:
            builder.build_portable_python_runtime(
                base_python_dir=base_python,
                source_site_packages_dir=site_packages,
                destination_dir=destination,
                vc_runtime_dir=vc_runtime,
            )

        message = str(error.value)
        assert label in message
        assert "expected AMD64 (0x8664)" in message
        assert "msvcp140.dll" in message
        assert not destination.exists()


def test_stage_vc_runtime_dlls_rejects_wrong_architecture(
    tmp_path: Path,
) -> None:
    builder = _load_script("portable_python_runtime")
    vc_runtime = _write_vc_runtime(tmp_path / "vc-runtime")
    for name in builder.VC_RUNTIME_DLLS:
        if name == "msvcp140.dll":
            _write_bytes(vc_runtime / name, _pe_image(0x014C, b"x86"))
    destination = tmp_path / "portable-python"
    destination.mkdir()

    with pytest.raises(RuntimeError) as error:
        builder.stage_vc_runtime_dlls(vc_runtime, destination)

    message = str(error.value)
    assert "msvcp140.dll targets x86 (I386), expected AMD64 (0x8664)" in message
    assert list(destination.iterdir()) == []


def test_non_pe_vc_runtime_dll_fails_closed(tmp_path: Path) -> None:
    builder = _load_script("portable_python_runtime")
    runtime_dir = _write_vc_runtime(tmp_path / "portable-python")
    _write_bytes(runtime_dir / "concrt140.dll", b"not a pe image\n")

    with pytest.raises(RuntimeError) as error:
        builder.verify_vc_runtime_layout(runtime_dir)

    message = str(error.value)
    assert "concrt140.dll is not a valid PE image" in message
    assert "--vc-runtime-dir" in message


def test_pe_machine_reads_amd64_and_rejects_truncated_images(
    tmp_path: Path,
) -> None:
    builder = _load_script("portable_python_runtime")
    good = tmp_path / "good.dll"
    _write_bytes(good, _pe_image(0x8664))
    assert builder.pe_machine(good) == 0x8664

    for name, content in (
        ("empty.dll", b""),
        ("short-dos.dll", b"MZ"),
        ("bad-signature.dll", _pe_image(0x8664)[:0x40] + b"NE\x00\x00"),
        ("no-pe-header.dll", _pe_image(0x8664)[:0x40]),
    ):
        path = tmp_path / name
        _write_bytes(path, content)
        assert builder.pe_machine(path) is None, name


def test_directory_candidates_with_wrong_architecture_are_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    builder = _load_script("portable_python_runtime")
    monkeypatch.setattr(builder, "_windows_vc_redist_candidates", lambda: ())
    base_python = tmp_path / "base-python"
    _write_vc_runtime(base_python, machine=0xAA64)
    site_packages = tmp_path / "site-packages"
    destination = tmp_path / "portable-python"
    _write(site_packages / "pymupdf" / "__init__.py", "kept\n")
    _write_record(
        site_packages / "pymupdf-1.27.2.3.dist-info", ("pymupdf/__init__.py",)
    )

    with pytest.raises(RuntimeError) as error:
        builder.build_portable_python_runtime(
            base_python_dir=base_python,
            source_site_packages_dir=site_packages,
            destination_dir=destination,
        )

    message = str(error.value)
    assert "ARM64" in message
    assert "expected AMD64 (0x8664)" in message
    assert not destination.exists()
