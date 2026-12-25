"""Stage the portable Windows Python runtime that the desktop package ships.

TRANSITIONAL PRUNING — read this before you change the lists below
===================================================================
``Lib/site-packages`` is staged from whatever the *build machine's* global
Python installation happens to contain (``.../Python312/Lib/site-packages``),
not from ``backend/pyproject.toml``. On the current build machine that is ~206
distributions, of which only 26 belong to the production dependency closure
(see the #426 dependency inventory). The exclusion lists below drop the other
172 at staging time, because the interpreter is shipped to users and the
build machine's development packages (PyQt6, OpenCV, SciPy, Jupyter, PyInstaller,
…) have no business being in a release.

This is a stop-gap, **not** the target architecture:

* it can only remove what one particular machine happened to install, so a
  freshly polluted machine silently grows the artifact again;
* every new entry needs a human decision and a re-run of the desktop
  verification, while a clean environment makes the whole mechanism moot.

The durable fix is to stage ``site-packages`` from an environment installed from
``backend/pyproject.toml`` alone (a throwaway venv, or the wheel set resolved
from the production closure) and delete this module's exclusion tables.

Everything not named below is copied unchanged. Two independent safety nets keep
this honest: ``scripts/package_windows_portable.ps1`` imports ``app.ipc_worker``
and ``app.main`` with the freshly staged interpreter before zipping, and the
desktop verification drives the packaged app.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import struct
import sys
from pathlib import Path
from typing import NamedTuple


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

# The C++ runtime DLLs PyMuPDF's ``_extra.pyd`` imports, plus the companions
# ``msvcp140.dll`` loads itself. The python.org embeddable zip only carries
# ``vcruntime140*.dll``; a Windows machine without the VC++ redistributable has
# no ``msvcp140.dll`` in System32 and ``import fitz`` fails. These files are
# redistributable under the Visual Studio redistributable terms and are taken from
# the build machine at packaging time instead of being committed here.
VC_RUNTIME_DLLS = (
    "concrt140.dll",
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "msvcp140_atomic_wait.dll",
    "msvcp140_codecvt_ids.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
)

VC_RUNTIME_SOURCE_GUIDANCE = (
    "Pass --vc-runtime-dir <dir> (or -VcRuntimeDir to "
    "scripts/package_windows_portable.ps1) pointing at the x64 "
    "Microsoft.VC143.CRT folder of the Visual Studio 2019/2022 redistributable "
    "(or an extracted x64 msvc-runtime wheel), or install the x64 VC++ "
    "redistributable on the build machine."
)

VC_RUNTIME_REQUIRED_MACHINE = 0x8664

_PE_MACHINE_NAMES = {
    0x014C: "x86 (I386)",
    0x01C0: "ARM",
    0x01C4: "ARMNT",
    0x0200: "IA64",
    0xAA64: "ARM64",
    0x8664: "AMD64",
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


# ---------------------------------------------------------------------------
# Transitional exclusion tables (see the module docstring).
#
# Rollback is one line: empty ``_EXCLUDED_DISTRIBUTION_GROUPS`` and the staging
# step copies the build machine's site-packages exactly as before. The library
# and DLL tables are independent and roll back the same way.
#
# Every group states why its distributions can be dropped. The evidence classes
# are: (a) not in the production dependency closure expanded from
# ``backend/pyproject.toml``; (b) not imported by any shipped code path — an AST
# scan of ``backend/app`` finds ten third-party top-level modules, all inside
# the closure; (c) imported only behind ``try``/``except ImportError`` by a
# library that is still shipped, so the library falls back.
# ---------------------------------------------------------------------------

_EXCLUDED_DISTRIBUTION_GROUPS: dict[str, tuple[str, tuple[str, ...]]] = {
    "qt-gui": (
        "Qt GUI stack. The desktop window is WebView2 plus the Vite bundle and "
        "no backend module imports PyQt6/PySide6.",
        ("pyqt6", "pyqt6-qt6", "pyqt6-sip"),
    ),
    "data-ml": (
        "Data/ML runtimes installed for unrelated development work. Nothing in "
        "the shipped code imports these data/ML stacks; numpy and scipy are now "
        "declared runtime dependencies of the deterministic compute kernels and "
        "stay in the production closure. The document pipeline uses PyMuPDF, "
        "Pillow, lxml, python-docx and python-pptx only.",
        (
            "polars-runtime-32",
            "opencv-contrib-python",
            "modelscope",
            "hf-xet",
            "tokenizers",
            "soundfile",
            "tiktoken",
            "polars",
            "turbovec",
            "huggingface-hub",
            "joblib",
            "fsspec",
        ),
    ),
    "jupyter": (
        "Jupyter/IPython stack. The portable runtime never starts a kernel, a "
        "debugger or a terminal, so neither the notebooks nor their frontends "
        "are reachable.",
        (
            "debugpy",
            "jedi",
            "pywinpty",
            "pyzmq",
            "ipython",
            "tornado",
            "prompt-toolkit",
            "wcwidth",
            "bleach",
            "parso",
            "traitlets",
            "json5",
            "tinycss2",
            "executing",
            "asttokens",
            "nbclient",
            "stack-data",
            "fastjsonschema",
            "send2trash",
            "webcolors",
            "terminado",
            "pure-eval",
            "webencodings",
            "decorator",
            "isoduration",
            "matplotlib-inline",
            "fqdn",
            "pandocfilters",
            "nest-asyncio2",
            "comm",
            "jsonpointer",
            "rfc3986-validator",
            "rfc3339-validator",
        ),
    ),
    "cloud-services": (
        "Cloud/service SDKs and web servers from development experiments. The "
        "desktop backend speaks NDJSON to the Tauri shell and httpx to the "
        "configured model endpoint; it serves no HTTP port and talks to no "
        "cloud storage.",
        (
            "botocore",
            "cryptography",
            "curl-cffi",
            "aiohttp",
            "azure-storage-blob",
            "redis",
            "pynacl",
            "werkzeug",
            "azure-core",
            "paramiko",
            "cffi",
            "azure-identity",
            "websockets",
            "invoke",
            "bcrypt",
            "boto3",
            "msal",
            "rq",
            "flask",
            "yarl",
            "s3transfer",
            "gunicorn",
            "websocket-client",
            "prometheus-client",
            "apscheduler",
            "typer",
            "pycparser",
            "multidict",
            "frozenlist",
            "croniter",
            "propcache",
            "argon2-cffi-bindings",
            "pyjwt",
            "msal-extensions",
            "jmespath",
            "itsdangerous",
            "aiohappyeyeballs",
            "argon2-cffi",
            "sse-starlette",
            "python-json-logger",
            "shellingham",
            "httpx-sse",
            "blinker",
            "async-lru",
            "aiosignal",
            "cobble",
        ),
    ),
    "windows-desktop-automation": (
        "Windows desktop automation for development scripts: pywin32 (plus its "
        ".pth path hack), psutil, pynput and clipboard helpers. The backend uses "
        "only stdlib ctypes and subprocess for process control.",
        ("pywin32", "psutil", "pynput", "pywin32-ctypes", "pyperclip"),
    ),
    "office-tools": (
        "Document tooling that is *not* on the shipped import path. The shipped "
        "office support is python-docx + python-pptx + lxml + PyMuPDF + "
        "XlsxWriter; these are separate converters, scrapers and report writers.",
        (
            "babel",
            "ppt-master",
            "yt-dlp",
            "reportlab",
            "nltk",
            "openpyxl",
            "jinja2",
            "olefile",
            "beautifulsoup4",
            "tqdm",
            "mistune",
            "mammoth",
            "svglib",
            "tabulate",
            "ebooklib",
            "soupsieve",
            "edge-tts",
            "pypandoc",
            "et-xmlfile",
            "markdownify",
            "cssselect2",
            "markupsafe",
        ),
    ),
    "llm-sdks": (
        "Third-party model SDKs and their schemas. Model access goes through "
        "httpx against the provider configured in the app, never through these "
        "clients.",
        (
            "openai",
            "google-genai",
            "rpds-py",
            "google-auth",
            "mcp",
            "jiter",
            "fastuuid",
            "oauthlib",
            "litellm-enterprise",
            "jsonschema",
            "litellm-proxy-extras",
            "referencing",
            "fastapi-sso",
            "distro",
            "jsonschema-specifications",
            "uri-template",
        ),
    ),
    "pyinstaller": (
        "PyInstaller toolchain. The release is built with Tauri plus a copied "
        "CPython runtime; nothing freezes Python at build or run time.",
        ("pyinstaller", "pyinstaller-hooks-contrib", "pefile", "altgraph"),
    ),
    "packaging-infrastructure": (
        "Build/install tooling left behind by pip runs on the build machine "
        "(pip itself, pip's dependency resolver leftovers, YAML/date/serialization "
        "helpers only those tools import).",
        (
            "pip",
            "regex",
            "python-dateutil",
            "pyasn1-modules",
            "pyyaml",
            "pyasn1",
            "arrow",
            "pydantic-settings",
            "tenacity",
            "filelock",
            "importlib-metadata",
            "platformdirs",
            "isodate",
            "python-dotenv",
            "tzlocal",
            "backoff",
            "six",
            "zipp",
        ),
    ),
    "httpx-cli-extras": (
        "httpx's optional command-line UI. ``httpx/__init__.py`` imports "
        "``httpx._main`` behind ``try``/``except ImportError``; without rich (and "
        "pygments, excluded as dev-only) the CLI is simply unavailable and the "
        "SDK path is untouched.",
        ("rich",),
    ),
    "dev-only": (
        "Development-only closure of ``backend/pyproject.toml`` (pytest and "
        "friends) plus the packages they pulled in. Tests never run inside the "
        "shipped interpreter.",
        (
            "pygments",
            "setuptools",
            "pytest",
            "charset-normalizer",
            "attrs",
            "urllib3",
            "packaging",
            "requests",
            "pluggy",
            "iniconfig",
        ),
    ),
}

# Distributions kept on purpose even though they are outside the production
# closure. Each one is a cheap, low-risk insurance policy against a guarded
# import path; they are listed here (not in the tables above) so that a reviewer
# sees the decision instead of a silent omission:
#   orjson            fastapi's optional JSON serializer, picked up by a guarded
#                     import on every API response — keeping it keeps response
#                     serialization byte-for-byte identical.
#   email-validator   pydantic/fastapi ``EmailStr`` support (guarded).
#   dnspython         email-validator's MX check (guarded); kept as its pair.
#   sniffio           anyio's async-library probe (guarded).
#   defusedxml        Pillow falls back to stdlib ElementTree for XMP/XML when it
#                     is missing; keeping it keeps the hardened parser.
#   tzdata            Windows has no system tz database; ``zoneinfo.ZoneInfo``
#                     raises ``ZoneInfoNotFoundError`` without it.

# Corrupt remnants of an interrupted install: the directory name itself is
# truncated ("~otebook" instead of "notebook") and the files are missing from
# every ``RECORD``, so RECORD-driven pruning cannot see them. They can never
# import, so they are dropped with the rest — but only while the pruning above is
# enabled, so emptying the group table restores the previous artifact exactly.
_UNOWNED_SITE_PACKAGES_PATHS: tuple[str, ...] = (
    "~otebook",
    "~otebook-7.6.0.dist-info",
    "litellm",
    "README.txt",
)

# Standard library parts that no shipped code path imports. The desktop UI is
# WebView2, the backend starts with ``python -u -m app.ipc_worker`` and installs
# nothing at run time, so the test suite, the pip bootstrapper, the IDE, Tk and
# the venv module are dead weight (``Lib/test`` alone is 29 MB unpacked).
_EXCLUDED_LIBRARY_DIRECTORIES: dict[str, str] = {
    "test": "CPython's own test suite; never imported by the application.",
    "ensurepip": "Only used by ``python -m ensurepip``; the package installs nothing.",
    "idlelib": "IDLE, the bundled editor.",
    "tkinter": "No Tk UI: the desktop window is WebView2.",
    "lib2to3": "Deprecated 2to3 refactoring tool.",
    "pydoc_data": "Data files for pydoc/help() rendering only.",
    "venv": "The portable runtime never creates a virtual environment.",
}

# CPython DLLs that only the removed stdlib parts or desktop features use. Keep
# ``_ssl``/``_hashlib``/``_sqlite3``/``_zoneinfo``/``pyexpat``/``_wmi``: they are
# on live paths (HTTPS to the model endpoint, the local store, time zones, XML,
# process observation).
_EXCLUDED_DLL_PATTERNS: dict[str, str] = {
    "_tkinter.pyd": "Tk binding for the removed ``Lib/tkinter``.",
    "tcl86t.dll": "Tcl runtime, only reachable through ``_tkinter``.",
    "tk86t.dll": "Tk runtime, only reachable through ``_tkinter``.",
    "_test*.pyd": "CPython test-extension counterparts of ``Lib/test``.",
    "_ctypes_test.pyd": "ctypes test stub.",
    "_msi.pyd": "MSI installer support; the portable build is a ZIP.",
    "winsound.pyd": "Sound playback; the application plays no audio.",
}


def _normalise_distribution(name: str) -> str:
    """Fold a distribution name the way PEP 503 does, so ``PyQt6_Qt6`` matches."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _excluded_distribution_reasons() -> dict[str, str]:
    """Flatten the group table into ``normalised name -> reason``."""
    reasons: dict[str, str] = {}
    for group, (reason, names) in _EXCLUDED_DISTRIBUTION_GROUPS.items():
        for name in names:
            key = _normalise_distribution(name)
            if key in reasons:
                raise ValueError(
                    f"{name!r} is listed twice in the exclusion groups "
                    f"({reasons[key]} and {group})"
                )
            reasons[key] = f"{group}: {reason}"
    return reasons


def _distribution_record_paths(dist_info_dir: Path) -> tuple[str, ...]:
    """RECORD paths that live inside site-packages, as POSIX relative paths.

    ``RECORD`` also lists ``../../../Scripts/...`` and ``__pycache__`` entries
    that are either outside site-packages or already covered by
    :data:`SKIP_DIR_NAMES`; those are dropped here.
    """
    record = dist_info_dir / "RECORD"
    if not record.is_file():
        return ()
    paths: list[str] = []
    for line in record.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        candidate = Path(line.split(",")[0])
        if candidate.is_absolute() or ".." in candidate.parts:
            continue
        paths.append(candidate.as_posix())
    return tuple(paths)


def _installed_distributions(
    site_packages_dir: Path,
) -> dict[str, tuple[str, tuple[str, ...]]]:
    """Map normalised distribution name -> (dist-info name, RECORD paths)."""
    installed: dict[str, tuple[str, tuple[str, ...]]] = {}
    for dist_info in sorted(site_packages_dir.glob("*.dist-info")):
        stem = dist_info.name[: -len(".dist-info")]
        distribution = _normalise_distribution(stem.rsplit("-", 1)[0])
        installed[distribution] = (dist_info.name, _distribution_record_paths(dist_info))
    return installed


class SitePackagesPrunePlan(NamedTuple):
    """What the staging step removes from the build machine's site-packages."""

    skip_paths: frozenset[str]
    excluded: tuple[str, ...]
    kept: tuple[str, ...]
    not_installed: tuple[str, ...]
    shared_top_level: tuple[str, ...]


def _top_level(path: str) -> str:
    return path.split("/", 1)[0]


def plan_site_packages_prune(site_packages_dir: Path) -> SitePackagesPrunePlan:
    """Work out which site-packages paths the transitional tables remove.

    A whole top-level entry is dropped only when no kept distribution claims it;
    shared namespaces (``google/``, ``azure/``, ``win32/`` …) fall back to
    deleting the excluded distributions' own RECORD paths, so a kept package can
    never lose a file to this step.
    """
    reasons = _excluded_distribution_reasons()
    installed = _installed_distributions(site_packages_dir)
    excluded = tuple(sorted(set(reasons) & set(installed)))
    kept = tuple(sorted(set(installed) - set(excluded)))
    not_installed = tuple(sorted(set(reasons) - set(installed)))

    kept_paths: set[str] = set()
    for name in kept:
        kept_paths.update(installed[name][1])
    kept_top_level = {_top_level(path) for path in kept_paths}

    excluded_paths: set[str] = set()
    for name in excluded:
        excluded_paths.update(installed[name][1])
    excluded_top_level = {_top_level(path) for path in excluded_paths}

    shared_top_level = excluded_top_level & kept_top_level
    skip_paths = excluded_top_level - kept_top_level
    # A distribution's own metadata directory is not always listed in its
    # RECORD, and stale dist-info would keep ``importlib.metadata`` advertising
    # a package that is gone.
    skip_paths.update(installed[name][0] for name in excluded)
    for path in excluded_paths:
        if _top_level(path) in shared_top_level and path not in kept_paths:
            skip_paths.add(path)

    if reasons:
        for relative in _UNOWNED_SITE_PACKAGES_PATHS:
            top_level = _top_level(relative)
            if top_level in kept_top_level:
                continue
            if (site_packages_dir / top_level).exists():
                skip_paths.add(top_level)

    return SitePackagesPrunePlan(
        skip_paths=frozenset(skip_paths),
        excluded=excluded,
        kept=kept,
        not_installed=not_installed,
        shared_top_level=tuple(sorted(shared_top_level)),
    )


def _measure_skipped_paths(
    site_packages_dir: Path, skip_paths: frozenset[str]
) -> tuple[int, int]:
    """Count files and bytes behind ``skip_paths`` (audit trail for the log)."""
    files = 0
    total = 0
    for relative in skip_paths:
        target = site_packages_dir / relative
        candidates = [target] if target.is_file() else target.rglob("*")
        for candidate in candidates:
            if candidate.is_file():
                files += 1
                total += candidate.stat().st_size
    return files, total


def _excluded_dll_names(dlls_dir: Path) -> frozenset[str]:
    if not dlls_dir.is_dir():
        return frozenset()
    names: set[str] = set()
    for pattern in _EXCLUDED_DLL_PATTERNS:
        names.update(match.name for match in dlls_dir.glob(pattern))
    return frozenset(names)


def _library_exclusions(
    lib_dir: Path, source_site_packages_dir: Path
) -> frozenset[str]:
    """``Lib`` entries to skip, including a redundant site-packages copy.

    ``Lib/site-packages`` is copied from the build Python and then thrown away
    in favour of ``source_site_packages_dir``; when both resolve to the same
    directory the first copy is pure I/O on a >1 GB tree.
    """
    skip = set(_EXCLUDED_LIBRARY_DIRECTORIES)
    if (lib_dir / "site-packages").resolve() == source_site_packages_dir:
        skip.add("site-packages")
    return frozenset(skip)


def _reset_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _copy_tree(
    source: Path, destination: Path, *, skip_relative: frozenset[str] = frozenset()
) -> None:
    """Copy ``source`` into ``destination``.

    ``skip_relative`` holds POSIX paths relative to ``source``; skipping a
    directory prunes its whole subtree. Empty means "copy everything else".
    """
    source = source.resolve()
    destination.mkdir(parents=True, exist_ok=True)

    def ignore(directory: str, names: list[str]) -> set[str]:
        relative = Path(directory).resolve().relative_to(source)
        prefix = "" if relative == Path(".") else f"{relative.as_posix()}/"
        return {
            name
            for name in names
            if name in SKIP_DIR_NAMES
            or name in SKIP_FILE_NAMES
            or any(name.endswith(suffix) for suffix in SKIP_FILE_SUFFIXES)
            or f"{prefix}{name}" in skip_relative
        }

    shutil.copytree(source, destination, ignore=ignore, dirs_exist_ok=True)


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


def _dll_lookup(directory: Path) -> dict[str, Path]:
    if not directory.is_dir():
        return {}
    return {
        entry.name.casefold(): entry
        for entry in directory.iterdir()
        if entry.is_file()
    }


def missing_vc_runtime_dlls(directory: Path) -> tuple[str, ...]:
    present = _dll_lookup(directory)
    return tuple(
        name for name in VC_RUNTIME_DLLS if name.casefold() not in present
    )


def pe_machine(path: Path) -> int | None:
    """Return the COFF Machine field of a PE image, or None if unreadable."""
    try:
        with path.open("rb") as handle:
            dos_header = handle.read(64)
            if len(dos_header) < 64 or dos_header[:2] != b"MZ":
                return None
            pe_offset = struct.unpack_from("<I", dos_header, 0x3C)[0]
            handle.seek(pe_offset)
            pe_header = handle.read(6)
    except OSError:
        return None
    if len(pe_header) < 6 or pe_header[:4] != b"PE\0\0":
        return None
    return struct.unpack_from("<H", pe_header, 4)[0]


def vc_runtime_architecture_problems(directory: Path) -> tuple[str, ...]:
    present = _dll_lookup(directory)
    problems: list[str] = []
    for name in VC_RUNTIME_DLLS:
        entry = present.get(name.casefold())
        if entry is None:
            continue
        machine = pe_machine(entry)
        if machine is None:
            problems.append(f"{name} is not a valid PE image")
        elif machine != VC_RUNTIME_REQUIRED_MACHINE:
            label = _PE_MACHINE_NAMES.get(machine, f"machine 0x{machine:04X}")
            problems.append(
                f"{name} targets {label}, expected AMD64 (0x8664)"
            )
    return tuple(problems)


def _vc_runtime_problems(directory: Path) -> tuple[str, ...]:
    problems = [
        f"missing {name}" for name in missing_vc_runtime_dlls(directory)
    ]
    problems.extend(vc_runtime_architecture_problems(directory))
    return tuple(problems)


def _windows_vc_redist_candidates() -> tuple[Path, ...]:
    if os.name != "nt":
        return ()
    candidates: list[Path] = []
    vctools = os.environ.get("VCToolsRedistDir")
    if vctools:
        candidates.extend(sorted(Path(vctools).glob("x64/Microsoft.VC*.CRT")))
    program_files_x86 = os.environ.get("ProgramFiles(x86)")
    if program_files_x86:
        visual_studio = Path(program_files_x86) / "Microsoft Visual Studio"
        for year in ("2022", "2019", "2017"):
            year_dir = visual_studio / year
            if year_dir.is_dir():
                candidates.extend(
                    sorted(
                        year_dir.glob(
                            "*/VC/Redist/MSVC/*/x64/Microsoft.VC*.CRT"
                        ),
                        reverse=True,
                    )
                )
    system_root = os.environ.get("SystemRoot")
    if system_root:
        candidates.append(Path(system_root) / "System32")
    return tuple(candidates)


def resolve_vc_runtime_source(
    *, base_python_dir: Path, vc_runtime_dir: Path | None = None
) -> Path:
    if vc_runtime_dir is not None:
        problems = _vc_runtime_problems(vc_runtime_dir)
        if problems:
            raise RuntimeError(
                f"VC++ runtime directory {vc_runtime_dir} is unusable: "
                f"{'; '.join(problems)}. {VC_RUNTIME_SOURCE_GUIDANCE}"
            )
        return vc_runtime_dir.resolve()

    candidates = (base_python_dir, *_windows_vc_redist_candidates())
    rejected: list[str] = []
    for candidate in candidates:
        problems = _vc_runtime_problems(candidate)
        if not problems:
            return candidate.resolve()
        rejected.append(f"{candidate} ({'; '.join(problems)})")
    searched = ", ".join(rejected) if rejected else "none"
    raise RuntimeError(
        "No directory with the complete x64 VC++ runtime DLL set was found "
        f"(required: {', '.join(VC_RUNTIME_DLLS)}; searched: {searched}). "
        f"{VC_RUNTIME_SOURCE_GUIDANCE}"
    )


def stage_vc_runtime_dlls(source_dir: Path, destination_dir: Path) -> None:
    problems = _vc_runtime_problems(source_dir)
    if problems:
        raise RuntimeError(
            f"VC++ runtime directory {source_dir} is unusable: "
            f"{'; '.join(problems)}. {VC_RUNTIME_SOURCE_GUIDANCE}"
        )
    present = _dll_lookup(source_dir)
    for name in VC_RUNTIME_DLLS:
        shutil.copy2(present[name.casefold()], destination_dir / name)


def verify_vc_runtime_layout(directory: Path) -> None:
    problems = _vc_runtime_problems(directory)
    if problems:
        raise RuntimeError(
            f"portable Python runtime at {directory} fails the VC++ runtime "
            f"check: {'; '.join(problems)}. {VC_RUNTIME_SOURCE_GUIDANCE}"
        )


def build_portable_python_runtime(
    *,
    base_python_dir: Path,
    source_site_packages_dir: Path,
    destination_dir: Path,
    vc_runtime_dir: Path | None = None,
) -> SitePackagesPrunePlan:
    base_python_dir = base_python_dir.resolve()
    source_site_packages_dir = source_site_packages_dir.resolve()
    destination_dir = destination_dir.resolve()
    vc_source_dir = resolve_vc_runtime_source(
        base_python_dir=base_python_dir, vc_runtime_dir=vc_runtime_dir
    )

    _reset_dir(destination_dir)

    for name in ROOT_FILES:
        source = base_python_dir / name
        if source.exists():
            shutil.copy2(source, destination_dir / name)
    stage_vc_runtime_dlls(vc_source_dir, destination_dir)
    verify_vc_runtime_layout(destination_dir)
    print(
        f"portable python VC runtime: staged {len(VC_RUNTIME_DLLS)} DLLs "
        f"from {vc_source_dir}"
    )

    root_dir_exclusions = {
        "DLLs": _excluded_dll_names(base_python_dir / "DLLs"),
        "Lib": _library_exclusions(
            base_python_dir / "Lib", source_site_packages_dir
        ),
    }
    for name in ROOT_DIRS:
        source = base_python_dir / name
        if source.exists():
            _copy_tree(
                source,
                destination_dir / name,
                skip_relative=root_dir_exclusions.get(name, frozenset()),
            )

    plan = plan_site_packages_prune(source_site_packages_dir)
    skipped_files, skipped_bytes = _measure_skipped_paths(
        source_site_packages_dir, plan.skip_paths
    )
    print(
        "portable python prune: "
        f"kept {len(plan.kept)} distributions, "
        f"pruned {len(plan.excluded)} of {len(plan.kept) + len(plan.excluded)}, "
        f"skipping {len(plan.skip_paths)} paths "
        f"({skipped_files:,d} files, {skipped_bytes:,d} bytes)"
    )
    if plan.shared_top_level:
        print(
            "portable python prune: shared top-level entries kept by "
            f"path-level removal: {', '.join(plan.shared_top_level)}"
        )
    if plan.not_installed:
        listed = ", ".join(plan.not_installed[:8])
        suffix = ", …" if len(plan.not_installed) > 8 else ""
        print(
            "portable python prune: "
            f"{len(plan.not_installed)} excluded distributions are not installed here "
            f"({listed}{suffix})"
        )

    target_site_packages_dir = destination_dir / "Lib" / "site-packages"
    if target_site_packages_dir.exists():
        shutil.rmtree(target_site_packages_dir)
    _copy_tree(
        source_site_packages_dir,
        target_site_packages_dir,
        skip_relative=plan.skip_paths,
    )
    _remove_editable_metadata(target_site_packages_dir)
    return plan


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-python-dir")
    parser.add_argument("--source-site-packages-dir")
    parser.add_argument("--destination-dir")
    parser.add_argument("--vc-runtime-dir")
    parser.add_argument(
        "--check-vc-runtime",
        metavar="DIR",
        help="verify DIR carries every required VC++ runtime DLL and exit",
    )
    args = parser.parse_args()

    if args.check_vc_runtime:
        try:
            verify_vc_runtime_layout(Path(args.check_vc_runtime))
        except RuntimeError as error:
            print(str(error), file=sys.stderr)
            raise SystemExit(1) from None
        return

    missing = [
        flag
        for flag, value in (
            ("--base-python-dir", args.base_python_dir),
            ("--source-site-packages-dir", args.source_site_packages_dir),
            ("--destination-dir", args.destination_dir),
        )
        if not value
    ]
    if missing:
        parser.error(f"required arguments missing: {', '.join(missing)}")

    build_portable_python_runtime(
        base_python_dir=Path(args.base_python_dir),
        source_site_packages_dir=Path(args.source_site_packages_dir),
        destination_dir=Path(args.destination_dir),
        vc_runtime_dir=(
            Path(args.vc_runtime_dir) if args.vc_runtime_dir else None
        ),
    )


if __name__ == "__main__":
    main()
