use std::collections::VecDeque;
use std::fs::{self, OpenOptions};
use std::io::{BufRead, BufReader, Read, Write as IoWrite};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::Manager;

const MAX_LOG_LINES: usize = 200;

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
    child: Option<Child>,
    port: u16,
    logs: VecDeque<String>,
    last_command: Option<String>,
    last_cwd: Option<String>,
    last_health_error: Option<String>,
    last_exit_code: Option<i32>,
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

fn python_candidates(backend_dir: &Path) -> Vec<PathBuf> {
    let mut candidates = Vec::new();

    if let Some(path) = std::env::var_os("ZHIFAN_PYTHON_PATH").map(PathBuf::from) {
        candidates.push(path);
    }

    candidates.push(backend_dir.join(".portable-python").join("python.exe"));
    candidates.push(backend_dir.join(".venv").join("Scripts").join("python.exe"));
    candidates.push(backend_dir.join(".venv").join("bin").join("python"));
    candidates.push(PathBuf::from("python"));
    candidates
}

fn resolve_python_path(backend_dir: &Path) -> Option<PathBuf> {
    python_candidates(backend_dir)
        .into_iter()
        .find(|path| path.components().count() == 1 || path.exists())
}

fn desktop_config_path() -> Option<PathBuf> {
    std::env::var_os("USERPROFILE")
        .map(PathBuf::from)
        .map(|path| path.join(".zhifan").join("config.json"))
}

fn desktop_config_has_api_key() -> bool {
    let Some(path) = desktop_config_path() else {
        return false;
    };

    let Ok(content) = fs::read_to_string(path) else {
        return false;
    };

    let Ok(payload) = serde_json::from_str::<serde_json::Value>(&content) else {
        return false;
    };

    payload
        .get("llm")
        .and_then(|llm| llm.get("api_key"))
        .and_then(|value| value.as_str())
        .map(|value| !value.trim().is_empty())
        .unwrap_or(false)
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

fn probe_backend_health(port: u16) -> Result<bool, String> {
    let url = format!("http://127.0.0.1:{}/health", port);
    match reqwest::blocking::get(&url) {
        Ok(response) => Ok(response.status().is_success()),
        Err(err) => Err(err.to_string()),
    }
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

        push_log(state, "[backend] Windows Job Object created (KILL_ON_JOB_CLOSE)");
        job
    }
}

#[cfg(target_os = "windows")]
fn assign_child_to_job(
    state: &SharedBackendState,
    child: &Child,
    job: winapi::shared::ntdef::HANDLE,
) {
    use winapi::um::handleapi::INVALID_HANDLE_VALUE;
    use winapi::um::processthreadsapi::OpenProcess;
    use winapi::um::winnt::{PROCESS_SET_QUOTA, PROCESS_TERMINATE};

    if job.is_null() {
        return;
    }

    unsafe {
        let proc_handle = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, 0, child.id());
        if proc_handle.is_null() || proc_handle == INVALID_HANDLE_VALUE {
            push_log(
                state,
                format!("[backend] WARN: OpenProcess(pid={}) failed", child.id()),
            );
            return;
        }
        let ok = winapi::um::jobapi2::AssignProcessToJobObject(job, proc_handle);
        winapi::um::handleapi::CloseHandle(proc_handle);
        if ok == 0 {
            push_log(
                state,
                format!(
                    "[backend] WARN: AssignProcessToJobObject(pid={}) failed",
                    child.id()
                ),
            );
        } else {
            push_log(
                state,
                format!("[backend] Child pid={} assigned to Job Object", child.id()),
            );
        }
    }
}

// ---------------------------------------------------------------------------
// Backend lifecycle
// ---------------------------------------------------------------------------

fn sync_child_state(state: &SharedBackendState) {
    let mut locked = state.lock().unwrap();
    let result = match locked.child.as_mut() {
        Some(child) => child.try_wait(),
        None => return,
    };

    match result {
        Ok(Some(status)) => {
            let code = status.code();
            push_log_locked(
                &mut locked,
                format!("[backend] Process exited with code {:?}", code),
            );
            locked.last_exit_code = code;
            locked.child = None;
        }
        Ok(None) => {}
        Err(err) => {
            push_log_locked(
                &mut locked,
                format!("[backend] Failed to inspect child process: {}", err),
            );
            locked.child = None;
        }
    }
}

fn spawn_backend(state: &SharedBackendState, port: u16) -> Result<Child, String> {
    let backend_dir = resolve_backend_dir().ok_or_else(|| {
        let message = "Backend dir not found. Set ZHIFAN_REPO_ROOT to the zhifan repository root."
            .to_string();
        push_log(state, format!("[backend] ERROR: {}", message));
        message
    })?;

    let python_exe = resolve_python_path(&backend_dir).ok_or_else(|| {
        let message = format!(
            "Python executable not found. Expected {} or {} or set ZHIFAN_PYTHON_PATH.",
            backend_dir.join(".portable-python").join("python.exe").display(),
            backend_dir.join(".venv").display()
        );
        push_log(state, format!("[backend] ERROR: {}", message));
        message
    })?;

    let command_for_log = format!(
        "{} -m uvicorn app.main:app --host 127.0.0.1 --port {}",
        python_exe.display(),
        port
    );
    let cwd_for_log = backend_dir.display().to_string();

    let mut cmd = Command::new(&python_exe);
    cmd.args([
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

    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x08000000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }

    match cmd.spawn() {
        Ok(mut child) => {
            #[cfg(target_os = "windows")]
            {
                let job = backend_job_handle(state);
                assign_child_to_job(state, &child, job);
            }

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
            Err(message)
        }
    }
}

fn start_backend_internal(state: &SharedBackendState) -> Result<String, String> {
    sync_child_state(state);

    let port = {
        let locked = state.lock().map_err(|err| err.to_string())?;
        if locked.child.is_some() {
            return Ok(format!("Backend already running on port {}", locked.port));
        }
        locked.port
    };

    match probe_backend_health(port) {
        Ok(true) => {
            push_log(
                state,
                format!("[backend] Healthy backend already running on port {}", port),
            );
            return Ok(format!("Backend already running on port {}", port));
        }
        Ok(false) => {
            if is_port_listening(port) {
                let message = format!("端口 {} 被其他进程占用或服务异常", port);
                {
                    let mut locked = state.lock().unwrap();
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
            if is_port_listening(port) {
                let message = format!("端口 {} 被其他进程占用或服务异常", port);
                {
                    let mut locked = state.lock().unwrap();
                    locked.last_health_error = Some(err.clone());
                }
                push_log(state, format!("[backend] {}: {}", message, err));
                return Err(message);
            }
        }
    }

    let child = spawn_backend(state, port)?;
    let mut locked = state.lock().map_err(|err| err.to_string())?;
    locked.child = Some(child);
    push_log_locked(
        &mut locked,
        format!("[backend] Process spawned on port {}", port),
    );
    Ok(format!("Backend starting on port {}", port))
}

fn stop_backend_internal(state: &SharedBackendState) -> Result<String, String> {
    sync_child_state(state);

    let (port, child) = {
        let mut locked = state.lock().map_err(|err| err.to_string())?;
        (locked.port, locked.child.take())
    };

    if let Some(mut child) = child {
        let _ = child.kill();
        let _ = child.wait();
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
    let child = {
        let mut locked = state.lock().unwrap();
        locked.child.take()
    };

    if let Some(mut child) = child {
        let _ = child.kill();
        let _ = child.wait();
        push_log(
            state,
            "[cleanup] Desktop child process terminated on window close",
        );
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

    let (port, has_child, recent_logs, last_command, last_cwd, last_exit_code) = {
        let locked = state.lock().map_err(|err| err.to_string())?;
        (
            locked.port,
            locked.child.is_some(),
            locked.logs.iter().cloned().collect::<Vec<_>>(),
            locked.last_command.clone(),
            locked.last_cwd.clone(),
            locked.last_exit_code,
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
                Some(format!(
                    "Desktop 已启动本地后端，监听 127.0.0.1:{}",
                    port
                ))
            } else {
                Some(format!("端口 {} 上已有健康后端服务", port))
            },
        )
    } else if has_child {
        (
            "starting",
            Some(format!(
                "Desktop 已启动后端进程，等待 http://127.0.0.1:{}/health 就绪",
                port
            )),
        )
    } else if port_in_use {
        (
            "error",
            Some(format!("端口 {} 被其他进程占用或服务异常", port)),
        )
    } else if let Some(code) = last_exit_code {
        (
            "error",
            Some(format!("Desktop 启动的后端已退出，exit code {:?}", code)),
        )
    } else {
        (
            "stopped",
            Some(format!("后端未运行，目标地址 127.0.0.1:{}", port)),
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
        child: None,
        port: 8010,
        logs: VecDeque::new(),
        last_command: None,
        last_cwd: None,
        last_health_error: None,
        last_exit_code: None,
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
                if desktop_config_has_api_key() {
                    slog("bg-thread: API key found, starting backend");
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
                } else {
                    slog("bg-thread: no API key, skipping backend start");
                    push_log(
                        &bg_state,
                        "[auto-start] skipped because no desktop API key configuration was found",
                    );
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
            child: None,
            port: 8010,
            logs: VecDeque::new(),
            last_command: None,
            last_cwd: None,
            last_health_error: None,
            last_exit_code: None,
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
            Some(&PathBuf::from("C:/repo/backend/.portable-python/python.exe"))
        );
    }

    #[cfg(target_os = "windows")]
    #[test]
    fn backend_job_handle_can_be_reused_without_holding_state_lock() {
        let state = Arc::new(Mutex::new(BackendState {
            child: None,
            port: 8010,
            logs: VecDeque::new(),
            last_command: None,
            last_cwd: None,
            last_health_error: None,
            last_exit_code: None,
            job: RawHandle(0x1234usize as _),
        }));

        let job = backend_job_handle(&state);
        push_log(&state, "[test] log after reading job handle");

        let locked = state.lock().unwrap();
        assert_eq!(job, 0x1234usize as _);
        assert_eq!(locked.logs.front().map(String::as_str), Some("[test] log after reading job handle"));
    }
}
