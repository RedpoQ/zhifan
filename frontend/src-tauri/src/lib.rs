use std::collections::VecDeque;
use std::fs::OpenOptions;
use std::io::{BufRead, BufReader, Read, Write as IoWrite};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::Manager;

const MAX_LOG_LINES: usize = 200;
const HEALTH_CHECK_TIMEOUT_MS: u64 = 1500;

// The supervisor remains the Unix process-group leader until it kills its own
// group. No saved PID/PGID is ever signalled after it may have been reused.
// Its stdin is a desktop-liveness pipe; EOF also handles abrupt desktop exit.
// Unix stdout is exclusively a bounded outcome pipe, read synchronously after
// supervisor exit. Backend stdout/stderr both go to the stderr log pipe.
// On Windows the launcher is suspended until Job Object assignment; the script
// gate is released only after its initial thread has been resumed.
const BACKEND_SUPERVISOR: &str = r#"
import json, os, signal, subprocess, sys, threading
if sys.stdin.buffer.readline() != b'start\n':
    sys.exit(1)
if os.name == 'posix':
    def stop_group():
        os.killpg(os.getpgrp(), signal.SIGKILL)
    def finish(code=None, error=None):
        try:
            def record():
                return json.dumps({'code': code, 'error': error}, ensure_ascii=True).encode('ascii')
            outcome = record()
            # Fit even the POSIX minimum PIPE_BUF in one write to an empty pipe.
            while len(outcome) > 512:
                error = error[:len(error) // 2]
                outcome = record()
            os.write(sys.stdout.fileno(), outcome)
        finally:
            stop_group()
    def watch_desktop():
        sys.stdin.buffer.read(1)
        stop_group()
    threading.Thread(target=watch_desktop, daemon=True).start()
    def failure(stage, error):
        message = f'Failed to {stage} backend: {type(error).__name__}: {error}'
        finish(error=message.encode('utf-8', errors='replace').decode('utf-8')[:256])
    try:
        # Replacing fd 1 prevents descendants from inheriting the outcome pipe.
        backend = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL, stdout=sys.stderr)
    except Exception as error:
        failure('launch', error)
    try:
        code = backend.wait()
    except Exception as error:
        failure('wait for', error)
    finish(code=code)
else:
    # CREATE_NO_WINDOW is not inherited by multiprocessing descendants.
    # Give the backend a hidden console that spawned workers can share.
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = subprocess.SW_HIDE
    backend = subprocess.Popen(sys.argv[1:], stdin=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NEW_CONSOLE,
                               startupinfo=startupinfo)
    # Preserve Windows DWORD exception codes; sys.exit() narrows via C long.
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.ExitProcess.argtypes = [wintypes.UINT]
    kernel32.ExitProcess(backend.wait())
"#;

// ---------------------------------------------------------------------------
// File-based startup log (writes beside the exe, no console needed)
// ---------------------------------------------------------------------------

fn log_file_path() -> PathBuf {
    std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.join("desktop-startup.log")))
        .unwrap_or_else(|| PathBuf::from("desktop-startup.log"))
}

fn slog(msg: &str) {
    let ts = chrono_stamp();
    let line = format!("[{}] {}\n", ts, msg);
    let _ = OpenOptions::new()
        .create(true)
        .append(true)
        .open(log_file_path())
        .and_then(|mut f| f.write_all(line.as_bytes()));
}

fn chrono_stamp() -> String {
    use std::time::SystemTime;
    let d = SystemTime::now()
        .duration_since(SystemTime::UNIX_EPOCH)
        .unwrap_or_default();
    let secs = d.as_secs();
    let h = (secs / 3600) % 24;
    let m = (secs / 60) % 60;
    let s = secs % 60;
    format!("{:02}:{:02}:{:02}.{:03}", h, m, s, d.subsec_millis())
}

// ---------------------------------------------------------------------------
// Backend state
// ---------------------------------------------------------------------------

type SharedBackendState = Arc<Mutex<BackendState>>;

struct BackendState {
    lifecycle: Arc<Mutex<()>>,
    child: Option<Child>,
    port: u16,
    logs: VecDeque<String>,
    last_command: Option<String>,
    last_cwd: Option<String>,
    last_error: Option<String>,
    last_health_error: Option<String>,
    last_exit_code: Option<i32>,
    start_in_progress: bool,
    #[cfg(target_os = "windows")]
    job: RawHandle,
}

#[cfg(target_os = "windows")]
struct RawHandle(winapi::shared::ntdef::HANDLE);

#[cfg(target_os = "windows")]
unsafe impl Send for RawHandle {}

#[cfg(target_os = "windows")]
fn backend_job_handle(state: &SharedBackendState) -> winapi::shared::ntdef::HANDLE {
    state
        .lock()
        .map(|locked| locked.job.0)
        .unwrap_or(std::ptr::null_mut())
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum WindowLifecycleEvent {
    CloseRequested,
    Destroyed,
    Other,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum WindowCloseBehavior {
    CleanupBackendAndExitApp,
    CleanupBackendOnly,
    Ignore,
}

fn window_close_behavior(event: WindowLifecycleEvent) -> WindowCloseBehavior {
    match event {
        WindowLifecycleEvent::CloseRequested => WindowCloseBehavior::CleanupBackendAndExitApp,
        WindowLifecycleEvent::Destroyed => WindowCloseBehavior::CleanupBackendOnly,
        WindowLifecycleEvent::Other => WindowCloseBehavior::Ignore,
    }
}

// ---------------------------------------------------------------------------
// Path resolution
// ---------------------------------------------------------------------------

fn repo_root_candidates() -> Vec<PathBuf> {
    let mut candidates = Vec::new();

    if let Some(root) = std::env::var_os("ZHIFAN_REPO_ROOT").map(PathBuf::from) {
        candidates.push(root);
    }

    if let Ok(current_exe) = std::env::current_exe() {
        if let Some(parent) = current_exe.parent() {
            candidates.extend(parent.ancestors().map(Path::to_path_buf));
        }
    }

    if let Ok(current_dir) = std::env::current_dir() {
        candidates.extend(current_dir.ancestors().map(Path::to_path_buf));
    }

    candidates
}

fn resolve_backend_dir() -> Option<PathBuf> {
    repo_root_candidates()
        .into_iter()
        .map(|root| root.join("backend"))
        .find(|backend| backend.join("app").join("main.py").exists())
}

fn python_candidates_with_mode(backend_dir: &Path, is_dev: bool) -> Vec<PathBuf> {
    let mut candidates = Vec::new();

    if let Some(path) = std::env::var_os("ZHIFAN_PYTHON_PATH").map(PathBuf::from) {
        candidates.push(path);
    }

    candidates.push(backend_dir.join(".portable-python").join("python.exe"));

    if is_dev {
        candidates.push(backend_dir.join(".venv").join("Scripts").join("python.exe"));
        candidates.push(backend_dir.join(".venv").join("bin").join("python"));
        candidates.push(PathBuf::from("python"));
    }

    candidates
}

fn python_candidates(backend_dir: &Path) -> Vec<PathBuf> {
    python_candidates_with_mode(backend_dir, cfg!(debug_assertions))
}

#[allow(dead_code)]
fn resolve_python_path_with_mode(backend_dir: &Path, is_dev: bool) -> Option<PathBuf> {
    python_candidates_with_mode(backend_dir, is_dev)
        .into_iter()
        .find(|path| path.components().count() == 1 || path.exists())
}

fn resolve_python_path(backend_dir: &Path) -> Option<PathBuf> {
    python_candidates(backend_dir)
        .into_iter()
        .find(|path| path.components().count() == 1 || path.exists())
}

// ---------------------------------------------------------------------------
// Backend log ring buffer
// ---------------------------------------------------------------------------

fn push_log_locked(state: &mut BackendState, message: impl Into<String>) {
    state.logs.push_front(message.into());
    while state.logs.len() > MAX_LOG_LINES {
        state.logs.pop_back();
    }
}

fn push_log(state: &SharedBackendState, message: impl Into<String>) {
    if let Ok(mut locked) = state.lock() {
        push_log_locked(&mut locked, message);
    }
}

fn read_pipe_lines<R: Read + Send + 'static>(
    pipe: R,
    label: &'static str,
    state: SharedBackendState,
) {
    std::thread::spawn(move || {
        let reader = BufReader::new(pipe);
        for line in reader.lines() {
            match line {
                Ok(content) => push_log(&state, format!("[backend:{}] {}", label, content)),
                Err(err) => {
                    push_log(
                        &state,
                        format!("[backend:{}] failed to read log line: {}", label, err),
                    );
                    break;
                }
            }
        }
    });
}

// ---------------------------------------------------------------------------
// Port & health helpers
// ---------------------------------------------------------------------------

fn is_port_listening(port: u16) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    TcpStream::connect_timeout(&addr, Duration::from_millis(250)).is_ok()
}

fn health_request_error(is_timeout: bool, detail: &str) -> String {
    if is_timeout {
        format!("health request timed out: {}", detail)
    } else {
        format!("health request failed: {}", detail)
    }
}

fn validate_backend_health_response(
    status: reqwest::StatusCode,
    body_text: &str,
) -> Result<bool, String> {
    if !status.is_success() {
        return Err(format!("health endpoint returned HTTP {}", status));
    }

    let body: serde_json::Value = serde_json::from_str(body_text)
        .map_err(|err| format!("health endpoint returned invalid JSON: {}", err))?;
    let identity_status = body
        .get("status")
        .and_then(serde_json::Value::as_str)
        .ok_or_else(|| "health JSON is missing string field 'status'".to_string())?;
    let service = body
        .get("service")
        .and_then(serde_json::Value::as_str)
        .ok_or_else(|| "health JSON is missing string field 'service'".to_string())?;

    if identity_status != "ok" {
        return Err(format!(
            "health endpoint reported status '{}' instead of 'ok'",
            identity_status
        ));
    }
    if service != "zhifan-backend" {
        return Err(format!(
            "health endpoint identified service '{}' instead of 'zhifan-backend'",
            service
        ));
    }

    // Version is informational: no validated cross-version compatibility
    // policy exists, so it does not override an explicit service identity.
    Ok(true)
}

fn probe_backend_health_url(url: &str) -> Result<bool, String> {
    let client = reqwest::blocking::Client::builder()
        .connect_timeout(Duration::from_millis(HEALTH_CHECK_TIMEOUT_MS))
        .timeout(Duration::from_millis(HEALTH_CHECK_TIMEOUT_MS))
        .build()
        .map_err(|err| err.to_string())?;
    let response = client
        .get(url)
        .send()
        .map_err(|err| health_request_error(err.is_timeout(), &err.to_string()))?;
    let status = response.status();
    let body_text = response
        .text()
        .map_err(|err| health_request_error(err.is_timeout(), &err.to_string()))?;
    validate_backend_health_response(status, &body_text)
}

fn probe_backend_health(port: u16) -> Result<bool, String> {
    let url = format!("http://127.0.0.1:{}/health", port);
    probe_backend_health_url(&url)
}

// ---------------------------------------------------------------------------
// Windows Job Object (kill children on parent exit)
// ---------------------------------------------------------------------------

#[cfg(target_os = "windows")]
fn create_kill_on_close_job(state: &SharedBackendState) -> winapi::shared::ntdef::HANDLE {
    use winapi::um::handleapi::INVALID_HANDLE_VALUE;
    use winapi::um::jobapi2::{CreateJobObjectW, SetInformationJobObject};
    use winapi::um::winnt::{
        JobObjectExtendedLimitInformation, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    unsafe {
        let job = CreateJobObjectW(std::ptr::null_mut(), std::ptr::null());
        if job.is_null() || job == INVALID_HANDLE_VALUE {
            push_log(state, "[backend] WARN: failed to create Windows Job Object");
            return std::ptr::null_mut();
        }

        let mut limits: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let size = std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32;

        let ok = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            &mut limits as *mut _ as *mut _,
            size,
        );

        if ok == 0 {
            push_log(
                state,
                "[backend] WARN: failed to set JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE",
            );
            winapi::um::handleapi::CloseHandle(job);
            return std::ptr::null_mut();
        }

        push_log(
            state,
            "[backend] Windows Job Object created (KILL_ON_JOB_CLOSE)",
        );
        job
    }
}

#[cfg(target_os = "windows")]
fn assign_child_to_job(
    state: &SharedBackendState,
    child: &Child,
    job: winapi::shared::ntdef::HANDLE,
) -> Result<(), String> {
    use std::os::windows::io::AsRawHandle;

    if job.is_null() {
        return Err("Windows Job Object unavailable; refusing unmanaged backend".into());
    }

    unsafe {
        let ok = winapi::um::jobapi2::AssignProcessToJobObject(job, child.as_raw_handle() as _);
        if ok == 0 {
            return Err(format!(
                "AssignProcessToJobObject failed: {}",
                std::io::Error::last_os_error()
            ));
        }
    }
    push_log(
        state,
        format!("[backend] Child pid={} assigned to Job Object", child.id()),
    );
    Ok(())
}

#[cfg(target_os = "windows")]
fn resume_suspended_child(child: &Child) -> Result<(), String> {
    use winapi::um::handleapi::{CloseHandle, INVALID_HANDLE_VALUE};
    use winapi::um::processthreadsapi::{OpenThread, ResumeThread};
    use winapi::um::winnt::THREAD_SUSPEND_RESUME;

    // Command does not expose its initial thread handle on stable Rust. A
    // suspended new process has exactly one thread and cannot spawn another.
    #[repr(C)]
    struct ThreadEntry {
        size: u32,
        usage: u32,
        thread_id: u32,
        owner_process_id: u32,
        base_priority: i32,
        delta_priority: i32,
        flags: u32,
    }
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateToolhelp32Snapshot(flags: u32, process_id: u32) -> winapi::shared::ntdef::HANDLE;
        fn Thread32First(snapshot: winapi::shared::ntdef::HANDLE, entry: *mut ThreadEntry) -> i32;
        fn Thread32Next(snapshot: winapi::shared::ntdef::HANDLE, entry: *mut ThreadEntry) -> i32;
    }
    unsafe {
        let snapshot = CreateToolhelp32Snapshot(0x00000004, 0); // TH32CS_SNAPTHREAD
        if snapshot == INVALID_HANDLE_VALUE {
            return Err(std::io::Error::last_os_error().to_string());
        }
        let mut entry: ThreadEntry = std::mem::zeroed();
        entry.size = std::mem::size_of::<ThreadEntry>() as u32;
        let mut found = Thread32First(snapshot, &mut entry);
        let mut result = Err("Suspended backend initial thread not found".to_string());
        while found != 0 {
            if entry.owner_process_id == child.id() {
                let thread = OpenThread(THREAD_SUSPEND_RESUME, 0, entry.thread_id);
                if thread.is_null() {
                    result = Err(std::io::Error::last_os_error().to_string());
                } else {
                    let resumed = ResumeThread(thread);
                    let error = std::io::Error::last_os_error();
                    CloseHandle(thread);
                    result = if resumed == u32::MAX {
                        Err(error.to_string())
                    } else {
                        Ok(())
                    };
                }
                break;
            }
            entry.size = std::mem::size_of::<ThreadEntry>() as u32;
            found = Thread32Next(snapshot, &mut entry);
        }
        CloseHandle(snapshot);
        result
    }
}

fn spawn_owned_process(state: &SharedBackendState, cmd: &mut Command) -> Result<Child, String> {
    #[cfg(unix)]
    {
        use std::os::unix::process::CommandExt;
        cmd.process_group(0);
        cmd.stdout(Stdio::piped());
    }
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        const CREATE_SUSPENDED: u32 = 0x00000004;
        cmd.creation_flags(CREATE_NO_WINDOW | CREATE_SUSPENDED);
    }
    cmd.stdin(Stdio::piped());
    let mut child = cmd.spawn().map_err(|err| err.to_string())?;
    #[cfg(target_os = "windows")]
    if let Err(err) = assign_child_to_job(state, &child, backend_job_handle(state))
        .and_then(|_| resume_suspended_child(&child))
    {
        let _ = child.kill();
        let _ = child.wait();
        return Err(err);
    }
    #[cfg(not(target_os = "windows"))]
    let _ = state;
    if let Err(err) = child.stdin.as_mut().unwrap().write_all(b"start\n") {
        drop(child.stdin.take());
        let _ = child.wait();
        return Err(format!("Failed to release backend startup gate: {}", err));
    }
    Ok(child)
}

fn terminate_owned_backend(locked: &mut BackendState) -> Result<bool, String> {
    #[cfg(target_os = "windows")]
    if !locked.job.0.is_null() {
        // This unnamed job contains only gated processes launched by this app.
        let ok = unsafe { winapi::um::jobapi2::TerminateJobObject(locked.job.0, 1) };
        if ok == 0 {
            return Err(format!(
                "TerminateJobObject failed: {}",
                std::io::Error::last_os_error()
            ));
        }
    }
    if let Some(child) = locked.child.as_mut() {
        // Unix EOF asks the still-live group leader to kill its own group.
        // Windows termination above kills all job descendants, even if the
        // supervisor/backend has already exited.
        drop(child.stdin.take());
        child.wait().map_err(|err| err.to_string())?;
        locked.child = None;
        Ok(true)
    } else {
        Ok(false)
    }
}

// ---------------------------------------------------------------------------
// Backend lifecycle
// ---------------------------------------------------------------------------

fn backend_exit_outcome(
    child: &mut Child,
    status: std::process::ExitStatus,
) -> (Option<i32>, Option<String>) {
    #[cfg(unix)]
    {
        #[derive(serde::Deserialize)]
        struct Outcome {
            code: Option<i32>,
            error: Option<String>,
        }

        let mut read_outcome = || -> Result<Outcome, String> {
            let pipe = child
                .stdout
                .take()
                .ok_or("missing supervisor outcome pipe")?;
            let mut bytes = Vec::new();
            // Only the exited supervisor owned this pipe's write end. Its
            // record is already available; no log-reader thread or state lock
            // handoff can race status publication or block pipe EOF.
            pipe.take(4097)
                .read_to_end(&mut bytes)
                .map_err(|err| err.to_string())?;
            if bytes.len() > 4096 {
                return Err("oversized supervisor outcome".into());
            }
            let outcome: Outcome = serde_json::from_slice(&bytes).map_err(|err| err.to_string())?;
            if outcome.code.is_none() && outcome.error.as_deref().unwrap_or("").is_empty() {
                return Err("empty supervisor outcome".into());
            }
            Ok(outcome)
        };
        match read_outcome() {
            Ok(outcome) => (outcome.code, outcome.error),
            Err(err) => (
                None,
                Some(format!(
                    "Unix backend supervisor exited without a valid outcome ({}): {}",
                    status, err
                )),
            ),
        }
    }
    #[cfg(not(unix))]
    {
        let _ = child;
        (status.code(), None)
    }
}

fn sync_child_state(state: &SharedBackendState) {
    let mut locked = state.lock().unwrap();
    let result = match locked.child.as_mut() {
        Some(child) => child.try_wait(),
        None => return,
    };

    match result {
        Ok(Some(status)) => {
            let (code, error) = backend_exit_outcome(locked.child.as_mut().unwrap(), status);
            push_log_locked(
                &mut locked,
                format!("[backend] Process exited with code {:?}", code),
            );
            locked.last_exit_code = code;
            if let Some(error) = error {
                push_log_locked(&mut locked, format!("[backend] {}", error));
                locked.last_error = Some(error);
            }
            if let Err(err) = terminate_owned_backend(&mut locked) {
                locked.last_error = Some(err);
            }
        }
        Ok(None) => {}
        Err(err) => {
            push_log_locked(
                &mut locked,
                format!("[backend] Failed to inspect child process: {}", err),
            );
            // Retain ownership on inspection failure; never allow a restart
            // while an old tree may still be running.
            locked.last_error = Some(err.to_string());
        }
    }
}

fn watch_backend_exit(state: &SharedBackendState, child_id: u32) {
    let weak = Arc::downgrade(state);
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_millis(50));
        let Some(state) = weak.upgrade() else { return };
        let lifecycle = state.lock().unwrap().lifecycle.clone();
        let _operation = lifecycle.lock().unwrap();
        if state.lock().unwrap().child.as_ref().map(Child::id) != Some(child_id) {
            return;
        }
        // Cleanup and diagnostics must not depend on a mounted launcher UI.
        sync_child_state(&state);
    });
}

fn set_last_error(state: &SharedBackendState, message: impl Into<String>) -> String {
    let message = message.into();
    if let Ok(mut locked) = state.lock() {
        locked.last_error = Some(message.clone());
    }
    message
}

fn clear_last_error(locked: &mut BackendState) {
    locked.last_error = None;
}

fn derive_backend_status(
    port: u16,
    has_child: bool,
    port_in_use: bool,
    last_exit_code: Option<i32>,
    last_error: Option<String>,
) -> (&'static str, Option<String>) {
    if has_child {
        return (
            "starting",
            Some(format!(
                "Desktop 已启动后端进程，等待 http://127.0.0.1:{}/health 就绪",
                port
            )),
        );
    }

    if let Some(message) = last_error {
        return ("error", Some(message));
    }

    if port_in_use {
        return (
            "error",
            Some(format!("端口 {} 被其他进程占用或服务异常", port)),
        );
    }

    if let Some(code) = last_exit_code {
        return (
            "error",
            Some(format!("Desktop 启动的后端已退出，exit code {:?}", code)),
        );
    }

    (
        "stopped",
        Some(format!("后端未运行，目标地址 127.0.0.1:{}", port)),
    )
}

fn spawn_backend(state: &SharedBackendState, port: u16) -> Result<Child, String> {
    let backend_dir = resolve_backend_dir().ok_or_else(|| {
        let message = "Backend dir not found. Set ZHIFAN_REPO_ROOT to the zhifan repository root."
            .to_string();
        push_log(state, format!("[backend] ERROR: {}", message));
        set_last_error(state, message)
    })?;

    let python_exe = resolve_python_path(&backend_dir).ok_or_else(|| {
        let is_dev = cfg!(debug_assertions);
        let message = if is_dev {
            format!(
                "Python executable not found. Expected {} or {} or set ZHIFAN_PYTHON_PATH.",
                backend_dir
                    .join(".portable-python")
                    .join("python.exe")
                    .display(),
                backend_dir.join(".venv").display()
            )
        } else {
            "portable python runtime missing / invalid".to_string()
        };
        push_log(state, format!("[backend] ERROR: {}", message));
        set_last_error(state, message)
    })?;

    let command_for_log = format!(
        "{} -m uvicorn app.main:app --host 127.0.0.1 --port {}",
        python_exe.display(),
        port
    );
    let cwd_for_log = backend_dir.display().to_string();

    let mut cmd = Command::new(&python_exe);
    cmd.args(["-u", "-c", BACKEND_SUPERVISOR])
        .arg(&python_exe)
        .args([
            "-m",
            "uvicorn",
            "app.main:app",
            "--app-dir",
            backend_dir.to_string_lossy().as_ref(),
            "--host",
            "127.0.0.1",
            "--port",
            &port.to_string(),
        ])
        .env("ZHIFAN_DESKTOP_MODE", "1")
        .current_dir(&backend_dir)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    match spawn_owned_process(state, &mut cmd) {
        Ok(mut child) => {
            #[cfg(not(unix))]
            if let Some(stdout) = child.stdout.take() {
                read_pipe_lines(stdout, "stdout", Arc::clone(state));
            }
            if let Some(stderr) = child.stderr.take() {
                read_pipe_lines(stderr, "stderr", Arc::clone(state));
            }

            let mut locked = state.lock().unwrap();
            locked.last_command = Some(command_for_log.clone());
            locked.last_cwd = Some(cwd_for_log.clone());
            locked.last_exit_code = None;
            locked.last_health_error = None;
            clear_last_error(&mut locked);
            push_log_locked(
                &mut locked,
                format!("[backend] Spawn command: {}", command_for_log),
            );
            push_log_locked(&mut locked, format!("[backend] CWD: {}", cwd_for_log));
            Ok(child)
        }
        Err(err) => {
            let message = format!("Failed to spawn backend: {}", err);
            push_log(state, format!("[backend] ERROR: {}", message));
            Err(set_last_error(state, message))
        }
    }
}

fn start_backend_internal(state: &SharedBackendState) -> Result<String, String> {
    let lifecycle = state
        .lock()
        .map_err(|err| err.to_string())?
        .lifecycle
        .clone();
    let _operation = lifecycle.lock().map_err(|err| err.to_string())?;
    start_backend_internal_with(
        state,
        probe_backend_health,
        is_port_listening,
        |state, port| {
            let child = spawn_backend(state, port)?;
            let child_id = child.id();
            let mut locked = state.lock().map_err(|err| err.to_string())?;
            locked.child = Some(child);
            Ok(child_id)
        },
    )
}

fn start_backend_internal_with<P, L, S>(
    state: &SharedBackendState,
    probe: P,
    port_is_listening: L,
    spawn: S,
) -> Result<String, String>
where
    P: FnOnce(u16) -> Result<bool, String>,
    L: FnOnce(u16) -> bool,
    S: FnOnce(&SharedBackendState, u16) -> Result<u32, String>,
{
    sync_child_state(state);

    let port = {
        let mut locked = state.lock().map_err(|err| err.to_string())?;
        if locked.child.is_some() {
            return Ok(format!("Backend already running on port {}", locked.port));
        }
        if locked.start_in_progress {
            return Ok(format!("Backend starting on port {}", locked.port));
        }
        locked.start_in_progress = true;
        clear_last_error(&mut locked);
        locked.port
    };

    let run_start = || -> Result<String, String> {
        match probe(port) {
            Ok(true) => {
                push_log(
                    state,
                    format!("[backend] Healthy backend already running on port {}", port),
                );
                return Ok(format!("Backend already running on port {}", port));
            }
            Ok(false) => {
                if port_is_listening(port) {
                    let message = format!("端口 {} 被其他进程占用或服务异常", port);
                    {
                        let mut locked = state.lock().unwrap();
                        locked.last_error = Some(message.clone());
                        locked.last_health_error = Some(format!(
                            "http://127.0.0.1:{}/health returned non-success status",
                            port
                        ));
                    }
                    push_log(state, format!("[backend] {}", message));
                    return Err(message);
                }
            }
            Err(err) => {
                if port_is_listening(port) {
                    let message = format!("端口 {} 被其他进程占用或服务异常", port);
                    {
                        let mut locked = state.lock().unwrap();
                        locked.last_error = Some(message.clone());
                        locked.last_health_error = Some(err.clone());
                    }
                    push_log(state, format!("[backend] {}: {}", message, err));
                    return Err(message);
                }
            }
        }

        let child_id = spawn(state, port)?;
        let mut locked = state.lock().map_err(|err| err.to_string())?;
        clear_last_error(&mut locked);
        push_log_locked(
            &mut locked,
            format!("[backend] Process spawned on port {}", port),
        );
        drop(locked);
        watch_backend_exit(state, child_id);
        Ok(format!("Backend starting on port {}", port))
    };

    let res = run_start();
    if let Ok(mut locked) = state.lock() {
        locked.start_in_progress = false;
    }
    res
}

fn stop_backend_internal(state: &SharedBackendState) -> Result<String, String> {
    let lifecycle = state
        .lock()
        .map_err(|err| err.to_string())?
        .lifecycle
        .clone();
    let _operation = lifecycle.lock().map_err(|err| err.to_string())?;
    let (port, stopped) = {
        let mut locked = state.lock().map_err(|err| err.to_string())?;
        let stopped = terminate_owned_backend(&mut locked)?;
        if stopped {
            locked.last_exit_code = None;
            clear_last_error(&mut locked);
        }
        (locked.port, stopped)
    };

    if stopped {
        push_log(
            state,
            format!("[backend] Desktop child on port {} stopped", port),
        );
        return Ok("Backend stopped".to_string());
    }

    if is_port_listening(port) {
        let message = format!(
            "端口 {} 上存在非 Desktop 管理的进程，已保留，未执行强制结束",
            port
        );
        push_log(state, format!("[backend] {}", message));
        return Ok(message);
    }

    Ok("Backend already stopped".to_string())
}

fn kill_backend(state: &SharedBackendState) {
    let lifecycle = state.lock().unwrap().lifecycle.clone();
    let _operation = lifecycle.lock().unwrap();
    let mut locked = state.lock().unwrap();
    match terminate_owned_backend(&mut locked) {
        Ok(stopped) => {
            if stopped {
                locked.last_exit_code = None;
                clear_last_error(&mut locked);
            }
            push_log_locked(&mut locked, "[cleanup] Desktop process tree stopped");
        }
        Err(err) => {
            push_log_locked(&mut locked, format!("[cleanup] {}", err));
            locked.last_error = Some(err);
        }
    }
}

fn cleanup_backend(state: &SharedBackendState, reason: &str) {
    kill_backend(state);
    push_log(state, format!("[cleanup] {}", reason));
}

#[cfg(target_os = "windows")]
impl Drop for BackendState {
    fn drop(&mut self) {
        use winapi::um::handleapi::{CloseHandle, INVALID_HANDLE_VALUE};

        if !self.job.0.is_null() && self.job.0 != INVALID_HANDLE_VALUE {
            unsafe {
                CloseHandle(self.job.0);
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Tauri commands
// ---------------------------------------------------------------------------

#[tauri::command]
fn start_backend(state: tauri::State<'_, SharedBackendState>) -> Result<String, String> {
    start_backend_internal(state.inner())
}

#[tauri::command]
fn stop_backend(state: tauri::State<'_, SharedBackendState>) -> Result<String, String> {
    stop_backend_internal(state.inner())
}

#[tauri::command]
fn check_backend_health(port: u16) -> Result<bool, String> {
    Ok(probe_backend_health(port).unwrap_or(false))
}

#[tauri::command]
fn get_backend_status(
    state: tauri::State<'_, SharedBackendState>,
) -> Result<serde_json::Value, String> {
    sync_child_state(state.inner());

    let (port, has_child, recent_logs, last_command, last_cwd, last_exit_code, last_error) = {
        let locked = state.lock().map_err(|err| err.to_string())?;
        (
            locked.port,
            locked.child.is_some(),
            locked.logs.iter().cloned().collect::<Vec<_>>(),
            locked.last_command.clone(),
            locked.last_cwd.clone(),
            locked.last_exit_code,
            locked.last_error.clone(),
        )
    };

    let port_in_use = is_port_listening(port);
    let (healthy, last_health_error) = match probe_backend_health(port) {
        Ok(true) => (true, None),
        Ok(false) => (
            false,
            Some(format!(
                "http://127.0.0.1:{}/health returned non-success status",
                port
            )),
        ),
        Err(err) => (false, Some(err)),
    };

    {
        let mut locked = state.lock().map_err(|err| err.to_string())?;
        locked.last_health_error = last_health_error.clone();
    }

    let (status, message) = if healthy {
        (
            "running",
            if has_child {
                Some(format!("Desktop 已启动本地后端，监听 127.0.0.1:{}", port))
            } else {
                Some(format!("端口 {} 上已有健康后端服务", port))
            },
        )
    } else {
        derive_backend_status(
            port,
            has_child,
            port_in_use,
            last_exit_code,
            last_error.clone(),
        )
    };

    Ok(serde_json::json!({
        "running": healthy,
        "healthy": healthy,
        "has_child": has_child,
        "controlled_by_desktop": has_child,
        "port": port,
        "port_in_use": port_in_use,
        "status": status,
        "message": message,
        "recent_logs": recent_logs,
        "last_error": last_error,
        "last_health_error": last_health_error,
        "last_exit_code": last_exit_code,
        "command": last_command,
        "cwd": last_cwd,
    }))
}

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    slog("=== process start ===");

    slog("init: creating backend state");
    let backend_state = Arc::new(Mutex::new(BackendState {
        lifecycle: Arc::new(Mutex::new(())),
        child: None,
        port: 8010,
        logs: VecDeque::new(),
        last_command: None,
        last_cwd: None,
        last_error: None,
        last_health_error: None,
        last_exit_code: None,
        start_in_progress: false,
        #[cfg(target_os = "windows")]
        job: RawHandle(std::ptr::null_mut()),
    }));

    #[cfg(target_os = "windows")]
    {
        slog("init: creating Windows Job Object");
        let job = create_kill_on_close_job(&backend_state);
        if let Ok(mut locked) = backend_state.lock() {
            locked.job = RawHandle(job);
        }
    }

    slog("init: building tauri app");
    let state_for_events = backend_state.clone();

    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_process::init())
        .manage(backend_state.clone())
        .setup(move |app| {
            slog("setup: entered");

            // --- 1. List all window labels from config ---
            let labels: Vec<String> = app.webview_windows().keys().cloned().collect();
            slog(&format!("setup: webview_windows() labels = {:?}", labels));

            // --- 2. Get or create the main window ---
            let main_window = match app.get_webview_window("main") {
                Some(win) => {
                    slog("setup: get_webview_window('main') = Some");
                    win
                }
                None => {
                    slog("setup: get_webview_window('main') = None, creating manually");
                    let win = tauri::WebviewWindowBuilder::new(
                        app,
                        "main",
                        tauri::WebviewUrl::App("index.html".into()),
                    )
                    .title("知返")
                    .inner_size(1200.0, 800.0)
                    .resizable(true)
                    .visible(true)
                    .build();
                    match win {
                        Ok(w) => {
                            slog("setup: manual window build succeeded");
                            w
                        }
                        Err(e) => {
                            let msg = format!("setup: FATAL - window build failed: {}", e);
                            slog(&msg);
                            return Err(Box::new(std::io::Error::new(
                                std::io::ErrorKind::Other,
                                msg,
                            )));
                        }
                    }
                }
            };

            // --- 3. Show and focus ---
            let show_result = main_window.show();
            slog(&format!("setup: main_window.show() = {:?}", show_result));

            let focus_result = main_window.set_focus();
            slog(&format!(
                "setup: main_window.set_focus() = {:?}",
                focus_result
            ));

            // --- 4. Start backend in background thread (non-blocking) ---
            let bg_state = backend_state.clone();
            std::thread::spawn(move || {
                slog("bg-thread: starting backend");
                // The local backend also serves the basic learning flow and the
                // desktop configuration endpoints.  API-key availability is an
                // optional AI capability, not a prerequisite for starting it.
                match start_backend_internal(&bg_state) {
                    Ok(msg) => {
                        slog(&format!("bg-thread: backend started: {}", msg));
                        push_log(&bg_state, format!("[auto-start] {}", msg));
                    }
                    Err(err) => {
                        slog(&format!("bg-thread: backend start failed: {}", err));
                        push_log(&bg_state, format!("[auto-start] {}", err));
                    }
                }
            });

            slog("setup: Ok(())");
            Ok(())
        })
        .on_window_event(move |window, event| {
            let lifecycle_event = match event {
                tauri::WindowEvent::CloseRequested { .. } => {
                    slog(&format!(
                        "on_window_event: CloseRequested on '{}'",
                        window.label()
                    ));
                    WindowLifecycleEvent::CloseRequested
                }
                tauri::WindowEvent::Destroyed => {
                    slog(&format!(
                        "on_window_event: Destroyed on '{}'",
                        window.label()
                    ));
                    WindowLifecycleEvent::Destroyed
                }
                _ => WindowLifecycleEvent::Other,
            };

            match window_close_behavior(lifecycle_event) {
                WindowCloseBehavior::CleanupBackendAndExitApp => {
                    cleanup_backend(
                        &state_for_events,
                        "main window close requested; exiting app",
                    );
                    slog("on_window_event: calling app.exit(0)");
                    window.app_handle().exit(0);
                }
                WindowCloseBehavior::CleanupBackendOnly => {
                    cleanup_backend(
                        &state_for_events,
                        "window destroyed; backend cleanup complete",
                    );
                }
                WindowCloseBehavior::Ignore => {}
            }
        })
        .invoke_handler(tauri::generate_handler![
            start_backend,
            stop_backend,
            check_backend_health,
            get_backend_status
        ])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");

    slog("=== run() returned (process exiting) ===");
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use super::*;
    use std::net::{TcpListener, TcpStream};
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::thread::JoinHandle;

    struct LoopbackHttpFixture {
        port: u16,
        shutdown: Arc<AtomicBool>,
        worker: Option<JoinHandle<()>>,
    }

    impl LoopbackHttpFixture {
        fn start(response: &'static [u8], response_delay: Duration) -> Self {
            let listener = (3100..3200)
                .find_map(|port| TcpListener::bind(("127.0.0.1", port)).ok())
                .expect("could not bind a free loopback port in the assigned 31xx range");
            let port = listener.local_addr().unwrap().port();
            listener.set_nonblocking(true).unwrap();

            let shutdown = Arc::new(AtomicBool::new(false));
            let worker_shutdown = shutdown.clone();
            let worker = std::thread::spawn(move || {
                while !worker_shutdown.load(Ordering::Acquire) {
                    match listener.accept() {
                        Ok((mut stream, _)) => {
                            let _ = stream.set_read_timeout(Some(Duration::from_millis(250)));
                            let mut request = [0; 1024];
                            let _ = stream.read(&mut request);
                            if !response_delay.is_zero() {
                                std::thread::sleep(response_delay);
                            }
                            let _ = stream.write_all(response);
                        }
                        Err(err) if err.kind() == std::io::ErrorKind::WouldBlock => {
                            std::thread::sleep(Duration::from_millis(10));
                        }
                        Err(_) => break,
                    }
                }
            });

            Self {
                port,
                shutdown,
                worker: Some(worker),
            }
        }
    }

    impl Drop for LoopbackHttpFixture {
        fn drop(&mut self) {
            self.shutdown.store(true, Ordering::Release);
            // Wake a worker waiting in nonblocking accept so join is prompt.
            let addr = SocketAddr::from(([127, 0, 0, 1], self.port));
            let _ = TcpStream::connect_timeout(&addr, Duration::from_millis(100));
            if let Some(worker) = self.worker.take() {
                worker
                    .join()
                    .expect("loopback HTTP fixture worker panicked");
            }
        }
    }

    fn test_backend_state(port: u16) -> SharedBackendState {
        Arc::new(Mutex::new(BackendState {
            lifecycle: Arc::new(Mutex::new(())),
            child: None,
            port,
            logs: VecDeque::new(),
            last_command: None,
            last_cwd: None,
            last_error: None,
            last_health_error: None,
            last_exit_code: None,
            start_in_progress: false,
            #[cfg(target_os = "windows")]
            job: RawHandle(std::ptr::null_mut()),
        }))
    }

    fn lifecycle_test_state() -> SharedBackendState {
        let state = Arc::new(Mutex::new(BackendState {
            lifecycle: Arc::new(Mutex::new(())),
            child: None,
            port: 0, // No test service or listening port is needed.
            logs: VecDeque::new(),
            last_command: None,
            last_cwd: None,
            last_error: None,
            last_health_error: None,
            last_exit_code: None,
            start_in_progress: false,
            #[cfg(target_os = "windows")]
            job: RawHandle(std::ptr::null_mut()),
        }));
        #[cfg(target_os = "windows")]
        {
            let job = create_kill_on_close_job(&state);
            assert!(!job.is_null(), "test Job Object must be available");
            state.lock().unwrap().job = RawHandle(job);
        }
        state
    }

    fn test_python() -> PathBuf {
        let backend = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../backend");
        #[cfg(target_os = "windows")]
        let python = backend.join(".venv/Scripts/python.exe");
        #[cfg(not(target_os = "windows"))]
        let python = backend.join(".venv/bin/python");
        assert!(python.is_file(), "canonical backend/.venv is required");
        python
    }

    fn owned_grandchild_fixture(
        state: &SharedBackendState,
        crash_backend: bool,
    ) -> std::sync::mpsc::Receiver<()> {
        // The grandchild retains stderr pointing at the backend log pipe.
        // EOF therefore proves it is gone, even after its backend parent exits.
        let fixture = r#"
import os, subprocess, sys, time
worker = subprocess.Popen(
    [sys.executable, '-u', '-c', 'import time; print("ready", flush=True); time.sleep(120)'],
    stdout=subprocess.PIPE, stderr=sys.stdout)
assert worker.stdout.readline().rstrip(b'\r\n') == b'ready'
print('ready', flush=True)
if sys.argv[1] == 'crash':
    os._exit(7)
time.sleep(120)
"#;
        let python = test_python();
        let mut cmd = Command::new(&python);
        cmd.args(["-u", "-c", BACKEND_SUPERVISOR])
            .arg(&python)
            .args([
                "-u",
                "-c",
                fixture,
                if crash_backend { "crash" } else { "wait" },
            ])
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());
        let mut child = spawn_owned_process(state, &mut cmd).unwrap();
        #[cfg(unix)]
        let stdout = child.stderr.take().unwrap();
        #[cfg(not(unix))]
        let stdout = child.stdout.take().unwrap();
        state.lock().unwrap().child = Some(child);
        let (ready_tx, ready_rx) = std::sync::mpsc::channel();
        let (done_tx, done_rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let mut reader = BufReader::new(stdout);
            let mut line = String::new();
            reader.read_line(&mut line).unwrap();
            ready_tx.send(line).unwrap();
            let mut rest = Vec::new();
            reader.read_to_end(&mut rest).unwrap();
            let _ = done_tx.send(());
        });
        assert_eq!(
            ready_rx
                .recv_timeout(Duration::from_secs(10))
                .unwrap()
                .trim_end_matches(['\r', '\n']),
            "ready"
        );
        done_rx
    }

    #[test]
    fn owned_grandchildren_exit_on_stop_close_crash_and_restart() {
        let state = lifecycle_test_state();
        let mut foreign = Command::new(test_python())
            .args([
                "-u",
                "-c",
                "import sys; print('ready', flush=True); sys.stdin.buffer.read(1)",
            ])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut line = String::new();
        BufReader::new(foreign.stdout.take().unwrap())
            .read_line(&mut line)
            .unwrap();
        assert_eq!(line.trim_end_matches(['\r', '\n']), "ready");

        // Reuse the same state/job across restarts, as the desktop does.
        for action in ["stop", "close", "crash", "pipe_eof", "stop"] {
            let done = owned_grandchild_fixture(&state, action == "crash");
            if action == "stop" || action == "close" {
                let mut locked = state.lock().unwrap();
                locked.last_exit_code = Some(7);
                locked.last_error = Some("previous failure".into());
            }
            match action {
                "close" => cleanup_backend(&state, "test window close"),
                "crash" => {
                    let deadline = std::time::Instant::now() + Duration::from_secs(10);
                    loop {
                        sync_child_state(&state);
                        if state.lock().unwrap().child.is_none() {
                            break;
                        }
                        assert!(
                            std::time::Instant::now() < deadline,
                            "crash cleanup timed out"
                        );
                        std::thread::sleep(Duration::from_millis(10));
                    }
                }
                #[cfg(unix)]
                "pipe_eof" => {
                    // Simulate desktop process exit closing its liveness pipe.
                    drop(state.lock().unwrap().child.as_mut().unwrap().stdin.take());
                    done.recv_timeout(Duration::from_secs(10))
                        .expect("EOF must kill the tree");
                    let deadline = std::time::Instant::now() + Duration::from_secs(10);
                    loop {
                        sync_child_state(&state);
                        if state.lock().unwrap().child.is_none() {
                            break;
                        }
                        assert!(
                            std::time::Instant::now() < deadline,
                            "EOF cleanup timed out"
                        );
                        std::thread::sleep(Duration::from_millis(10));
                    }
                    assert!(foreign.try_wait().unwrap().is_none());
                    continue;
                }
                _ => {
                    stop_backend_internal(&state).unwrap();
                }
            }
            done.recv_timeout(Duration::from_secs(10))
                .unwrap_or_else(|err| panic!("grandchild survived {}: {}", action, err));
            assert!(state.lock().unwrap().child.is_none());
            let locked = state.lock().unwrap();
            if action == "crash" {
                assert_eq!(locked.last_exit_code, Some(7));
                assert_eq!(
                    derive_backend_status(
                        locked.port,
                        false,
                        false,
                        locked.last_exit_code,
                        locked.last_error.clone(),
                    )
                    .0,
                    "error"
                );
            } else {
                assert_eq!(locked.last_exit_code, None);
                assert_eq!(locked.last_error, None);
                assert_eq!(
                    derive_backend_status(
                        locked.port,
                        false,
                        false,
                        locked.last_exit_code,
                        locked.last_error.clone(),
                    )
                    .0,
                    "stopped"
                );
            }
            drop(locked);
            assert!(
                foreign.try_wait().unwrap().is_none(),
                "foreign process must survive"
            );
        }
        // Stopping with no owned backend also preserves the foreign process.
        stop_backend_internal(&state).unwrap();
        assert!(foreign.try_wait().unwrap().is_none());
        drop(foreign.stdin.take());
        assert!(foreign.wait().unwrap().success());
    }

    #[cfg(unix)]
    fn wait_for_backend_exit(state: &SharedBackendState) {
        let deadline = std::time::Instant::now() + Duration::from_secs(10);
        loop {
            sync_child_state(state);
            if state.lock().unwrap().child.is_none() {
                return;
            }
            assert!(
                std::time::Instant::now() < deadline,
                "backend exit timed out"
            );
            std::thread::sleep(Duration::from_millis(10));
        }
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn windows_backend_and_spawned_worker_share_a_hidden_console() {
        let fixture = r#"
import multiprocessing
probe = '''
import ctypes, json
from ctypes import wintypes
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
user32 = ctypes.WinDLL('user32', use_last_error=True)
kernel32.GetConsoleWindow.restype = wintypes.HWND
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
handle = kernel32.GetConsoleWindow()
print(json.dumps({'role': role, 'handle': handle,
                  'visible': bool(user32.IsWindowVisible(handle))}), flush=True)
'''
if __name__ == '__main__':
    exec("role = 'backend'\n" + probe)
    worker = multiprocessing.get_context('spawn').Process(
        target=exec, args=("role = 'spawned'\n" + probe,))
    worker.start()
    worker.join(10)
    if worker.is_alive():
        worker.terminate()
        worker.join(5)
        raise RuntimeError('spawned console probe timed out')
    assert worker.exitcode == 0, worker.exitcode
"#;
        let state = lifecycle_test_state();
        let python = test_python();
        let mut cmd = Command::new(&python);
        cmd.args(["-u", "-c", BACKEND_SUPERVISOR])
            .arg(&python)
            .args(["-u", "-c", fixture])
            .stdout(Stdio::piped());
        let mut child = spawn_owned_process(&state, &mut cmd).unwrap();
        let mut stdout = child.stdout.take().unwrap();
        state.lock().unwrap().child = Some(child);
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let mut output = String::new();
            let result = stdout.read_to_string(&mut output).map(|_| output);
            let _ = tx.send(result);
        });
        let output = rx.recv_timeout(Duration::from_secs(20));
        // Clean up the entire job even if the probe failed or timed out.
        let deadline = std::time::Instant::now() + Duration::from_secs(5);
        while state.lock().unwrap().child.is_some() && std::time::Instant::now() < deadline {
            sync_child_state(&state);
            std::thread::sleep(Duration::from_millis(10));
        }
        let exit_code = state.lock().unwrap().last_exit_code;
        stop_backend_internal(&state).unwrap();
        let output = output.expect("console probe timed out").unwrap();
        assert_eq!(exit_code, Some(0), "console probe failed: {output}");
        let records: Vec<serde_json::Value> = output
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(records.len(), 2, "{output}");
        assert_eq!(records[0]["role"], "backend");
        assert_eq!(records[1]["role"], "spawned");
        let handle = records[0]["handle"].as_u64().unwrap();
        assert_ne!(handle, 0, "backend must own a console to pass to workers");
        for record in &records {
            assert_eq!(record["handle"].as_u64(), Some(handle));
            assert_eq!(record["visible"], false, "{record}");
        }
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn windows_supervisor_preserves_native_exception_code() {
        let state = lifecycle_test_state();
        let python = test_python();
        let mut cmd = Command::new(&python);
        cmd.args(["-u", "-c", BACKEND_SUPERVISOR])
            .arg(&python)
            .args([
                "-c",
                "import ctypes; ctypes.windll.kernel32.ExitProcess(0xC0000005)",
            ]);
        let child = spawn_owned_process(&state, &mut cmd).unwrap();
        let child_id = child.id();
        state.lock().unwrap().child = Some(child);
        watch_backend_exit(&state, child_id);
        let deadline = std::time::Instant::now() + Duration::from_secs(10);
        while state.lock().unwrap().child.is_some() && std::time::Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(10));
        }
        let code = state.lock().unwrap().last_exit_code;
        stop_backend_internal(&state).unwrap();
        assert_eq!(code, Some(0xC0000005u32 as i32));
    }

    #[test]
    fn backend_crash_cleanup_does_not_require_status_polling() {
        let state = lifecycle_test_state();
        let closed = owned_grandchild_fixture(&state, true);
        let child_id = state.lock().unwrap().child.as_ref().unwrap().id();
        watch_backend_exit(&state, child_id);
        let result = closed.recv_timeout(Duration::from_secs(10));
        let deadline = std::time::Instant::now() + Duration::from_secs(3);
        while state.lock().unwrap().child.is_some() && std::time::Instant::now() < deadline {
            std::thread::sleep(Duration::from_millis(10));
        }
        let exited = state.lock().unwrap().child.is_none();
        stop_backend_internal(&state).unwrap();
        result.expect("owned worker survived backend crash without UI status polling");
        assert!(exited);
    }

    #[cfg(unix)]
    #[test]
    fn unix_backend_exit_outcome_is_synchronous_and_separate_from_logs() {
        for code in [0, 7] {
            let state = lifecycle_test_state();
            let python = test_python();
            let mut cmd = Command::new(&python);
            cmd.args(["-u", "-c", BACKEND_SUPERVISOR])
                .arg(&python)
                .args([
                    "-c",
                    // Backend stdout cannot corrupt the private outcome pipe.
                    "import sys; print('not an outcome', flush=True); sys.exit(int(sys.argv[1]))",
                    &code.to_string(),
                ])
                .stderr(Stdio::null());
            let child = spawn_owned_process(&state, &mut cmd).unwrap();
            state.lock().unwrap().child = Some(child);
            wait_for_backend_exit(&state);
            let locked = state.lock().unwrap();
            assert_eq!(locked.last_exit_code, Some(code));
            assert_eq!(locked.last_error, None);
            let (status, message) = derive_backend_status(
                locked.port,
                false,
                false,
                locked.last_exit_code,
                locked.last_error.clone(),
            );
            assert_eq!(status, "error");
            assert!(message.unwrap().contains(&format!("exit code {}", code)));
        }
    }

    #[cfg(unix)]
    #[test]
    fn unix_backend_launch_failure_publishes_diagnostic_before_status() {
        let state = lifecycle_test_state();
        let mut cmd = Command::new(test_python());
        cmd.args(["-u", "-c", BACKEND_SUPERVISOR])
            // A directory cannot be executed as a backend, even as root.
            .arg(env!("CARGO_MANIFEST_DIR"))
            .stderr(Stdio::null());
        let child = spawn_owned_process(&state, &mut cmd).unwrap();
        state.lock().unwrap().child = Some(child);
        wait_for_backend_exit(&state);
        let locked = state.lock().unwrap();
        assert_eq!(locked.last_exit_code, None);
        let error = locked
            .last_error
            .clone()
            .expect("launch failure diagnostic");
        assert!(error.contains("Failed to launch backend: PermissionError:"));
        let (status, message) = derive_backend_status(
            locked.port,
            false,
            false,
            locked.last_exit_code,
            locked.last_error.clone(),
        );
        assert_eq!(status, "error");
        assert_eq!(message.as_deref(), Some(error.as_str()));
        assert!(locked.logs.iter().any(|line| line.contains(&error)));
    }

    #[test]
    fn close_requested_requires_cleanup_and_exit() {
        assert_eq!(
            window_close_behavior(WindowLifecycleEvent::CloseRequested),
            WindowCloseBehavior::CleanupBackendAndExitApp
        );
    }

    #[test]
    fn destroyed_only_requires_cleanup() {
        assert_eq!(
            window_close_behavior(WindowLifecycleEvent::Destroyed),
            WindowCloseBehavior::CleanupBackendOnly
        );
    }

    #[test]
    fn other_event_is_ignored() {
        assert_eq!(
            window_close_behavior(WindowLifecycleEvent::Other),
            WindowCloseBehavior::Ignore
        );
    }

    #[test]
    fn cleanup_backend_is_idempotent() {
        let state = Arc::new(Mutex::new(BackendState {
            lifecycle: Arc::new(Mutex::new(())),
            child: None,
            port: 8010,
            logs: VecDeque::new(),
            last_command: None,
            last_cwd: None,
            last_error: None,
            last_health_error: None,
            last_exit_code: None,
            start_in_progress: false,
            #[cfg(target_os = "windows")]
            job: RawHandle(std::ptr::null_mut()),
        }));
        cleanup_backend(&state, "first call");
        cleanup_backend(&state, "second call");
        let locked = state.lock().unwrap();
        assert!(locked.child.is_none());
    }

    #[test]
    fn portable_python_runtime_is_preferred_when_present() {
        let candidates = python_candidates(Path::new("C:/repo/backend"));

        assert_eq!(
            candidates.first(),
            Some(&PathBuf::from(
                "C:/repo/backend/.portable-python/python.exe"
            ))
        );
    }

    #[test]
    fn test_python_candidates_dev_mode() {
        let candidates = python_candidates_with_mode(Path::new("C:/repo/backend"), true);
        assert!(candidates.contains(&PathBuf::from("python")));
        assert!(candidates.contains(&PathBuf::from("C:/repo/backend/.venv/Scripts/python.exe")));
    }

    #[test]
    fn test_python_candidates_packaged_mode() {
        let candidates = python_candidates_with_mode(Path::new("C:/repo/backend"), false);
        assert!(!candidates.contains(&PathBuf::from("python")));
        assert!(!candidates.contains(&PathBuf::from("C:/repo/backend/.venv/Scripts/python.exe")));
        assert_eq!(
            candidates.last(),
            Some(&PathBuf::from(
                "C:/repo/backend/.portable-python/python.exe"
            ))
        );
    }

    #[test]
    fn test_concurrent_start_mutex() {
        let state = Arc::new(Mutex::new(BackendState {
            lifecycle: Arc::new(Mutex::new(())),
            child: None,
            port: 8010,
            logs: VecDeque::new(),
            last_command: None,
            last_cwd: None,
            last_error: None,
            last_health_error: None,
            last_exit_code: None,
            start_in_progress: false,
            #[cfg(target_os = "windows")]
            job: RawHandle(std::ptr::null_mut()),
        }));

        // 模拟抢占成功
        {
            let mut locked = state.lock().unwrap();
            locked.start_in_progress = true;
        }

        // 模拟另一个并发调用，此时应该直接返回 "Backend starting on port 8010"
        let res = start_backend_internal(&state);
        assert!(res.is_ok());
        assert!(res.unwrap().contains("starting"));

        // 模拟抢占结束
        {
            let mut locked = state.lock().unwrap();
            locked.start_in_progress = false;
        }
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn backend_job_handle_can_be_reused_without_holding_state_lock() {
        let state = lifecycle_test_state();

        let job = backend_job_handle(&state);
        push_log(&state, "[test] log after reading job handle");

        let locked = state.lock().unwrap();
        assert_eq!(job, locked.job.0);
        assert_eq!(
            locked.logs.front().map(String::as_str),
            Some("[test] log after reading job handle")
        );
    }

    #[test]
    fn backend_health_probe_reports_timeout_error() {
        let message = health_request_error(true, "deadline elapsed");
        assert!(message.contains("timed out"));
        assert!(message.contains("deadline elapsed"));
    }

    #[test]
    fn backend_health_probe_times_out_on_delayed_loopback_http_response() {
        let fixture = LoopbackHttpFixture::start(
            b"HTTP/1.1 200 OK\r\nContent-Length: 42\r\nConnection: close\r\n\r\n{\"status\":\"ok\",\"service\":\"zhifan-backend\"}",
            Duration::from_millis(2100),
        );

        let error = probe_backend_health(fixture.port).unwrap_err();
        assert!(
            error.contains("timed out"),
            "unexpected health error: {error}"
        );
    }

    #[test]
    fn backend_health_probe_accepts_zhifan_identity_without_version_gate() {
        for body in [
            r#"{"status":"ok","service":"zhifan-backend","version":"unknown"}"#,
            r#"{"status":"ok","service":"zhifan-backend"}"#,
        ] {
            assert_eq!(
                validate_backend_health_response(reqwest::StatusCode::OK, body),
                Ok(true),
                "version metadata must not gate explicit backend identity: {body}"
            );
        }
    }

    #[test]
    fn backend_health_probe_rejects_wrong_or_missing_service() {
        for body in [
            r#"{"status":"ok","service":"other-service"}"#,
            r#"{"status":"ok"}"#,
        ] {
            let result = validate_backend_health_response(reqwest::StatusCode::OK, body);
            assert!(
                result.is_err(),
                "unexpectedly accepted response: {:?}",
                result
            );
        }
    }

    #[test]
    fn backend_health_probe_rejects_wrong_status_and_malformed_json() {
        assert!(validate_backend_health_response(
            reqwest::StatusCode::OK,
            r#"{"status":"starting","service":"zhifan-backend"}"#,
        )
        .is_err());

        assert!(validate_backend_health_response(reqwest::StatusCode::OK, "not-json",).is_err());
    }

    #[test]
    fn backend_health_probe_rejects_non_success_http_status() {
        let error = validate_backend_health_response(
            reqwest::StatusCode::SERVICE_UNAVAILABLE,
            r#"{"status":"ok","service":"zhifan-backend"}"#,
        )
        .unwrap_err();
        assert!(error.contains("503"));
    }

    #[test]
    fn backend_health_probe_reports_network_error() {
        assert!(probe_backend_health_url("http://127.0.0.1:0/health").is_err());
    }

    #[test]
    fn occupied_port_with_unknown_service_fails_without_spawning() {
        let fixture = LoopbackHttpFixture::start(
            b"HTTP/1.1 200 OK\r\nContent-Length: 43\r\nConnection: close\r\n\r\n{\"status\":\"ok\",\"service\":\"unknown-service\"}",
            Duration::ZERO,
        );
        let state = test_backend_state(fixture.port);
        let result = start_backend_internal(&state);
        assert!(result.is_err());
        let locked = state.lock().unwrap();
        assert!(
            locked.child.is_none(),
            "unknown service must not spawn a backend"
        );
        assert!(locked
            .last_error
            .as_deref()
            .unwrap_or_default()
            .contains("占用"));
        drop(locked);

        assert!(
            is_port_listening(fixture.port),
            "unknown service listener was killed"
        );
        assert!(probe_backend_health(fixture.port).is_err());
    }

    #[test]
    fn normal_startup_spawns_when_port_is_free() {
        let state = test_backend_state(3118);
        let result = start_backend_internal_with(
            &state,
            |_| Err("connection refused".to_string()),
            |_| false,
            |_, _| Ok(0),
        );
        assert!(result.unwrap().contains("starting"));
        assert!(state.lock().unwrap().child.is_none());
    }

    #[test]
    fn normal_startup_reuses_a_valid_existing_backend() {
        let fixture = LoopbackHttpFixture::start(
            b"HTTP/1.1 200 OK\r\nContent-Length: 42\r\nConnection: close\r\n\r\n{\"status\":\"ok\",\"service\":\"zhifan-backend\"}",
            Duration::ZERO,
        );
        let state = test_backend_state(fixture.port);
        let result = start_backend_internal(&state);
        assert!(result.unwrap().contains("already running"));
        assert!(state.lock().unwrap().child.is_none());
    }

    #[test]
    fn backend_status_prefers_last_error_over_generic_stopped_state() {
        let status = derive_backend_status(
            8010,
            false,
            false,
            None,
            Some("portable python runtime missing / invalid".to_string()),
        );

        assert_eq!(status.0, "error");
        assert_eq!(
            status.1.as_deref(),
            Some("portable python runtime missing / invalid")
        );
    }
}
