"""Launch fake DSH through a Linux loader that needs LD_LIBRARY_PATH."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.agent.dsh_transport import RuntimeProcess
from app.services.agent.runtime_assembly import _run_dsh_probe

FAKE_DSH = Path(__file__).with_name("fixtures") / "fake_dsh_runtime.py"
LIBRARY = "libzhifan_dsh_loader_fixture.so"


@pytest.mark.skipif(sys.platform != "linux", reason="exercises the Linux ELF loader")
def test_dsh_loads_with_only_path_and_library_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    compiler = shutil.which("cc")
    if compiler is None:
        pytest.fail("DSH loader smoke requires cc to build its temporary Linux fixture.")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "zhifan-dsh-python").symlink_to(sys.executable)
    launcher = tmp_path / "dsh-launcher"
    subprocess.run(
        [compiler, "-shared", "-fPIC", "-o", str(tmp_path / LIBRARY), "-x", "c", "-"],
        input="void needs_library_path(void) {}\n",
        text=True,
        check=True,
    )
    subprocess.run(
        [compiler, "-o", str(launcher), "-x", "c", "-", f"-L{tmp_path}", f"-l:{LIBRARY}"],
        input=(
            "#include <unistd.h>\n"
            "void needs_library_path(void);\n"
            "int main(int argc, char **argv) {\n"
            "    needs_library_path();\n"
            "    if (argc < 2) return 2;\n"
            "    execvp(argv[1], argv + 1);\n"
            "    return 126;\n"
            "}\n"
        ),
        text=True,
        check=True,
    )

    # Preserve the runner's library directory if its Python also needs it.
    loader_paths = os.pathsep.join(filter(None, (str(tmp_path), os.environ.get("LD_LIBRARY_PATH"))))
    for name in tuple(os.environ):
        monkeypatch.delenv(name)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setenv("LD_LIBRARY_PATH", loader_paths)

    launch = (str(launcher), "zhifan-dsh-python")
    process = RuntimeProcess(
        (*launch, str(FAKE_DSH), "--profile", "sdk"),
        env={"DSH_HOME": str(tmp_path)},
        cwd=tmp_path,
    )
    try:
        response = process.request("initialize", timeout_seconds=5)
        assert response["serverInfo"]["name"] == "deepseek-harness-sdk-runtime"
    finally:
        process.terminate(timeout_seconds=2)

    assert _run_dsh_probe(launch, ("--version",), tmp_path).startswith("Python ")
