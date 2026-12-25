"""Resolve frontend resources without escaping the bundled resource directory."""

from pathlib import Path, PureWindowsPath


def resolve_frontend_path(root: Path, requested_path: str) -> Path:
    """Use the framework-decoded URL path; never perform a second URL decode.

    Reject Windows path syntax on every platform so a Linux build cannot hide
    a drive-relative or backslash traversal that behaves differently on Windows.
    Resolve symlinks before checking directory membership, including index.html.
    """
    if "\x00" in requested_path or "\\" in requested_path or PureWindowsPath(requested_path).drive:
        raise ValueError("Invalid frontend resource path")
    directory = root.resolve()
    candidate = (directory / requested_path).resolve()
    candidate.relative_to(directory)
    return candidate
