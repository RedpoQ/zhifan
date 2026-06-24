"""知返启动器进程管理。"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

_BACKEND_PORT = 8010
_FRONTEND_PORT = 5173
_IS_WINDOWS = os.name == "nt"


def _hidden_startupinfo() -> subprocess.STARTUPINFO | None:
    if not _IS_WINDOWS:
        return None
    startup_info = subprocess.STARTUPINFO()
    startup_info.dwFlags = subprocess.STARTF_USESHOWWINDOW
    startup_info.wShowWindow = 0
    return startup_info


def _creation_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if _IS_WINDOWS else 0


@dataclass
class ServiceState:
    name: str
    port: int
    process: subprocess.Popen | None = None
    running: bool = False
    ready: bool = False
    log_lines: list[str] = field(default_factory=list)

    def append_log(self, line: str) -> None:
        self.log_lines.append(line)
        if len(self.log_lines) > 500:
            self.log_lines.pop(0)


class ProcessManager:
    def __init__(self, project_root: Path) -> None:
        self._project_root = project_root
        self._backend = ServiceState("后端", _BACKEND_PORT)
        self._frontend = ServiceState("前端", _FRONTEND_PORT)
        self._lock = threading.Lock()
        self._on_status_change: Callable[[], None] | None = None

    @property
    def backend(self) -> ServiceState:
        return self._backend

    @property
    def frontend(self) -> ServiceState:
        return self._frontend

    def set_on_status_change(self, callback: Callable[[], None]) -> None:
        self._on_status_change = callback

    def _notify_change(self) -> None:
        if self._on_status_change:
            try:
                self._on_status_change()
            except Exception:
                pass

    def _resolve_python(self) -> str | None:
        candidates = [
            os.environ.get("ZHIFAN_PYTHON_PATH"),
            str(self._project_root / "backend" / ".venv" / "Scripts" / "python.exe"),
            r"D:\zhifan\backend\.venv\Scripts\python.exe",
        ]
        for candidate in candidates:
            if candidate and Path(candidate).exists():
                return candidate
        return None

    def start_backend(self, env: dict[str, str] | None = None) -> bool:
        with self._lock:
            if self._backend.process and self._backend.process.poll() is None:
                return True

            python_exe = self._resolve_python()
            if not python_exe:
                self._backend.append_log("[错误] 未找到后端 Python 解释器")
                self._notify_change()
                return False

            backend_dir = self._project_root / "backend"
            cmd = [
                python_exe,
                "-m",
                "uvicorn",
                "app.main:app",
                "--app-dir",
                str(backend_dir),
                "--host",
                "127.0.0.1",
                "--port",
                str(_BACKEND_PORT),
                "--reload",
            ]
            process_env = os.environ.copy()
            if env:
                process_env.update(env)

            try:
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(backend_dir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    env=process_env,
                    startupinfo=_hidden_startupinfo(),
                    creationflags=_creation_flags(),
                )
            except Exception as exc:
                self._backend.append_log(f"[错误] 启动失败: {exc}")
                self._notify_change()
                return False

            self._backend.process = proc
            self._backend.running = True
            self._backend.ready = False
            self._backend.log_lines.clear()
            self._backend.append_log(f"[启动] PID={proc.pid}")
            self._notify_change()

        threading.Thread(target=self._read_output, args=(self._backend,), daemon=True).start()
        threading.Thread(target=self._wait_ready, args=(self._backend,), daemon=True).start()
        return True

    def start_frontend(self) -> bool:
        with self._lock:
            if self._frontend.process and self._frontend.process.poll() is None:
                return True

            npm_cmd = shutil.which("npm.cmd") or shutil.which("npm") or "npm.cmd"
            try:
                proc = subprocess.Popen(
                    [npm_cmd, "run", "dev"],
                    cwd=str(self._project_root / "frontend"),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    startupinfo=_hidden_startupinfo(),
                    creationflags=_creation_flags(),
                )
            except Exception as exc:
                self._frontend.append_log(f"[错误] 启动失败: {exc}")
                self._notify_change()
                return False

            self._frontend.process = proc
            self._frontend.running = True
            self._frontend.ready = False
            self._frontend.log_lines.clear()
            self._frontend.append_log(f"[启动] PID={proc.pid}")
            self._notify_change()

        threading.Thread(target=self._read_output, args=(self._frontend,), daemon=True).start()
        threading.Thread(target=self._wait_ready, args=(self._frontend,), daemon=True).start()
        return True

    def start_all(self, env: dict[str, str] | None = None) -> None:
        self.start_backend(env)
        threading.Timer(0.5, self.start_frontend).start()

    def stop_all(self) -> None:
        self._stop_service(self._backend)
        self._stop_service(self._frontend)

    def _stop_service(self, service: ServiceState) -> None:
        with self._lock:
            proc = service.process
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
                except Exception:
                    pass
                service.append_log("[停止] 服务已停止")

            service.process = None
            service.running = False
            service.ready = False
            self._notify_change()

    def _read_output(self, service: ServiceState) -> None:
        proc = service.process
        if not proc or not proc.stdout:
            return
        try:
            for line in proc.stdout:
                with self._lock:
                    service.append_log(line.decode("utf-8", errors="replace").rstrip())
                self._notify_change()
        except Exception:
            pass

        with self._lock:
            service.running = False
            service.ready = False
            service.append_log("[退出] 进程已退出")
        self._notify_change()

    def _wait_ready(self, service: ServiceState) -> None:
        import socket

        deadline = time.time() + 30
        while time.time() < deadline:
            if not service.running:
                return
            try:
                with socket.create_connection(("127.0.0.1", service.port), timeout=1):
                    with self._lock:
                        service.ready = True
                    self._notify_change()
                    return
            except OSError:
                time.sleep(0.5)

        with self._lock:
            service.append_log("[警告] 等待就绪超时（30秒）")
        self._notify_change()
