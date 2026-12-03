"""Precompile the shipped Python modules imported during backend startup."""

from __future__ import annotations

from pathlib import Path
import importlib
import py_compile
import sys


def compile_runtime_modules(runtime_lib: Path) -> int:
    sources = {
        source
        for module in tuple(sys.modules.values())
        if (filename := getattr(module, "__file__", None)) is not None
        and (source := Path(filename)).suffix == ".py"
        and source.is_relative_to(runtime_lib)
    }
    for source in sorted(sources):
        py_compile.compile(
            str(source),
            doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
        )
    return len(sources)


def main(backend_dir: Path) -> None:
    sys.path.insert(0, str(backend_dir.resolve()))
    importlib.import_module("app.ipc_worker")
    importlib.import_module("app.main")

    count = compile_runtime_modules(Path(sys.prefix) / "Lib")
    if count == 0:
        raise RuntimeError("No startup modules from the staged Python runtime were found")
    print(f"Precompiled {count} portable Python runtime startup modules")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
