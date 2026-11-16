use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};
use std::fs::OpenOptions;
use std::io::{BufRead, BufReader, Read, Write as IoWrite};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, ExitStatus, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};
use serde::{Deserialize, Serialize};
use tauri::Manager;

const MAX_LOG_LINES: usize = 200;
const IPC_PROTOCOL_VERSION: u32 = 1;
const IPC_READY_TIMEOUT: Duration = Duration::from_secs(30);
const IPC_DEFAULT_TIMEOUT: Duration = Duration::from_secs(30);
const IPC_UPLOAD_TIMEOUT: Duration = Duration::from_secs(180);
const IPC_UPLOAD_PATH: &str = "/api/documents/upload";
const IPC_MAX_UPLOAD_BYTES: usize = 24 * 1024 * 1024;
const IPC_MAX_FRAME_BYTES: usize = 32 * 1024 * 1024;
const IPC_STOP_TIMEOUT: Duration = Duration::from_secs(5);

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

#[derive(Clone)]
struct IpcBridge {
    stdin: Arc<Mutex<Option<ChildStdin>>>,
    pending: Arc<Mutex<HashMap<String, Arc<PendingRequest>>>>,
    ready: Arc<(Mutex<Option<Result<(), String>>>, Condvar)>,
    next_id: Arc<AtomicU64>,
    exited: Arc<AtomicBool>,
    cancelled: Arc<Mutex<HashSet<String>>>,
}

impl Default for IpcBridge {
    fn default() -> Self {
        Self {
            stdin: Arc::new(Mutex::new(None)),
            pending: Arc::new(Mutex::new(HashMap::new())),
            ready: Arc::new((Mutex::new(None), Condvar::new())),
            next_id: Arc::new(AtomicU64::new(0)),
            exited: Arc::new(AtomicBool::new(true)),
            cancelled: Arc::new(Mutex::new(HashSet::new())),
        }
    }
}

struct PendingRequest {
    slot: Mutex<Option<IpcCompletion>>,
    cv: Condvar,
}

#[derive(Clone)]
enum IpcCompletion {
    Result(IpcResponse),
    Error(IpcErrorPayload),
}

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
    ipc: IpcBridge,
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
// Window geometry persistence
// ---------------------------------------------------------------------------
//
// The state file lives beside the existing desktop configuration
// (``~/.zhifan/config.json`` owned by ``backend/app/services/desktop_config_service.py``),
// so the desktop shell does not introduce a second data-location convention.
// Reads are best effort and never create anything; writes happen only on a
// debounced resize/move boundary or while closing the window.

const WINDOW_STATE_DIR: &str = ".zhifan";
const WINDOW_STATE_FILE: &str = "window-state.json";
const DEFAULT_WINDOW_WIDTH: u32 = 1200;
const DEFAULT_WINDOW_HEIGHT: u32 = 800;
const MIN_WINDOW_WIDTH: u32 = 320;
const MIN_WINDOW_HEIGHT: u32 = 240;
const MAX_WINDOW_DIMENSION: u32 = 100_000;
// The title bar/top strip must be reachable. Requiring only the window body to
// overlap a monitor lets the taskbar (or the screen edge) cover the only way
// to drag the window back.
const TITLEBAR_STRIP_HEIGHT: i64 = 32;
const MIN_VISIBLE_TITLEBAR_WIDTH: i64 = 120;
const WINDOW_STATE_WRITE_DEBOUNCE: Duration = Duration::from_millis(400);

// Serializes the temp-file + rename sequence between the debounce thread and
// the close path. Both may be alive briefly at the same time.
static WINDOW_STATE_WRITE_LOCK: Mutex<()> = Mutex::new(());

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct WindowState {
    #[serde(default)]
    x: Option<i32>,
    #[serde(default)]
    y: Option<i32>,
    width: u32,
    height: u32,
    #[serde(default)]
    maximized: bool,
}

impl WindowState {
    fn default_geometry(maximized: bool) -> Self {
        Self {
            x: None,
            y: None,
            width: DEFAULT_WINDOW_WIDTH,
            height: DEFAULT_WINDOW_HEIGHT,
            maximized,
        }
    }
}

/// Validated state handed to the window builder; ``from_saved`` is false when
/// the persisted state was missing or rejected, in which case the window keeps
/// the tauri.conf defaults instead of applying a stale physical size.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct RestoredWindowState {
    x: Option<i32>,
    y: Option<i32>,
    width: u32,
    height: u32,
    maximized: bool,
    from_saved: bool,
}

impl Default for RestoredWindowState {
    fn default() -> Self {
        Self {
            x: None,
            y: None,
            width: DEFAULT_WINDOW_WIDTH,
            height: DEFAULT_WINDOW_HEIGHT,
            maximized: false,
            from_saved: false,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct MonitorBounds {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
    work_area_x: i32,
    work_area_y: i32,
    work_area_width: u32,
    work_area_height: u32,
}

/// A testable view of the window flags plus the two geometry calls. Keeping
/// this separate from `tauri::Window` lets the capture/record orchestration be
/// unit-tested without a real window.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct WindowSnapshot {
    outer_position: Option<(i32, i32)>,
    inner_size: Option<(u32, u32)>,
    maximized: bool,
    minimized: bool,
}

impl WindowSnapshot {
    fn normal_state(&self) -> Option<WindowState> {
        if self.maximized || self.minimized {
            return None;
        }
        let (x, y) = self.outer_position?;
        let (width, height) = self.inner_size?;
        if !valid_window_dimensions(width, height) {
            return None;
        }
        Some(WindowState {
            x: Some(x),
            y: Some(y),
            width,
            height,
            maximized: false,
        })
    }
}

fn window_state_path() -> Option<PathBuf> {
    user_home_dir().map(|home| home.join(WINDOW_STATE_DIR).join(WINDOW_STATE_FILE))
}

#[cfg(target_os = "windows")]
fn user_home_dir() -> Option<PathBuf> {
    std::env::var_os("USERPROFILE")
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
        .or_else(|| {
            let drive = std::env::var_os("HOMEDRIVE")?;
            let path = std::env::var_os("HOMEPATH")?;
            let mut home = PathBuf::from(drive);
            home.push(path);
            Some(home)
        })
}

#[cfg(not(target_os = "windows"))]
fn user_home_dir() -> Option<PathBuf> {
    std::env::var_os("HOME")
        .filter(|value| !value.is_empty())
        .map(PathBuf::from)
}

fn valid_window_dimensions(width: u32, height: u32) -> bool {
    (MIN_WINDOW_WIDTH..=MAX_WINDOW_DIMENSION).contains(&width)
        && (MIN_WINDOW_HEIGHT..=MAX_WINDOW_DIMENSION).contains(&height)
}

/// The window's top strip must sit inside a monitor work area, and at least
/// 120px of it must be horizontally visible there. This deliberately allows a
/// window whose body hangs below/above the screen as long as its top strip can
/// be grabbed; the taskbar (work area) can never cover the title bar.
fn titlebar_is_visible_on_monitor(state: &WindowState, monitor: &MonitorBounds) -> bool {
    let (Some(x), Some(y)) = (state.x, state.y) else {
        return false;
    };
    let strip_top = i64::from(y);
    let strip_bottom = strip_top + TITLEBAR_STRIP_HEIGHT;
    let work_top = i64::from(monitor.work_area_y);
    let work_bottom = work_top + i64::from(monitor.work_area_height);
    if strip_top < work_top || strip_bottom > work_bottom {
        return false;
    }

    let left = i64::from(x).max(i64::from(monitor.work_area_x));
    let right = (i64::from(x) + i64::from(state.width))
        .min(i64::from(monitor.work_area_x) + i64::from(monitor.work_area_width));
    right - left >= MIN_VISIBLE_TITLEBAR_WIDTH
}

fn window_is_visible_on_any_monitor(state: &WindowState, monitors: &[MonitorBounds]) -> bool {
    monitors
        .iter()
        .any(|monitor| titlebar_is_visible_on_monitor(state, monitor))
}

/// Decide what to apply at startup. Missing state, invalid dimensions, a
/// half-written position or a title bar that is not reachable inside any
/// current monitor work area all fall back to the shipped 1200x800 default.
fn resolve_window_state(
    saved: Option<WindowState>,
    monitors: &[MonitorBounds],
) -> RestoredWindowState {
    let Some(saved) = saved else {
        return RestoredWindowState::default();
    };
    if !valid_window_dimensions(saved.width, saved.height) {
        return RestoredWindowState::default();
    }

    // A maximized window with no normal geometry yet (saved before the first
    // resize) is still usable: restore the saved/default size, then maximize.
    // Any other state without a position is not trustworthy.
    let has_position = saved.x.is_some() || saved.y.is_some();
    if has_position {
        if saved.x.is_none()
            || saved.y.is_none()
            || !window_is_visible_on_any_monitor(&saved, monitors)
        {
            return RestoredWindowState::default();
        }
    } else if !saved.maximized {
        return RestoredWindowState::default();
    }

    RestoredWindowState {
        x: saved.x,
        y: saved.y,
        width: saved.width,
        height: saved.height,
        maximized: saved.maximized,
        from_saved: true,
    }
}

fn parse_window_state(text: &str) -> Option<WindowState> {
    serde_json::from_str(text).ok()
}

fn load_window_state(path: &Path) -> Option<WindowState> {
    let text = std::fs::read_to_string(path).ok()?;
    parse_window_state(&text)
}

fn monitor_bounds(window: &tauri::Window) -> Vec<MonitorBounds> {
    match window.available_monitors() {
        Ok(monitors) => monitors
            .iter()
            .map(|monitor| {
                let position = monitor.position();
                let size = monitor.size();
                let work_area = monitor.work_area();
                MonitorBounds {
                    x: position.x,
                    y: position.y,
                    width: size.width,
                    height: size.height,
                    work_area_x: work_area.position.x,
                    work_area_y: work_area.position.y,
                    work_area_width: work_area.size.width,
                    work_area_height: work_area.size.height,
                }
            })
            .collect(),
        Err(err) => {
            slog(&format!("window-state: available_monitors failed: {}", err));
            Vec::new()
        }
    }
}

fn window_state_temp_path(state_path: &Path) -> Option<PathBuf> {
    let parent = state_path.parent()?;
    Some(parent.join(format!(
        ".{}.{}.tmp",
        WINDOW_STATE_FILE,
        std::process::id()
    )))
}

/// Best-effort startup cleanup of a temp file left by this same process id
/// (e.g. a crash mid-write). Failure is silent; it is never required for the
/// state file itself to be usable.
fn cleanup_stale_window_state_temp(state_path: &Path) {
    if let Some(temp) = window_state_temp_path(state_path) {
        let _ = std::fs::remove_file(temp);
    }
}

fn write_window_state_file(path: &Path, state: &WindowState) -> std::io::Result<()> {
    let Some(parent) = path.parent() else {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "window state path has no parent",
        ));
    };
    let json = serde_json::to_string(state)
        .map_err(|err| std::io::Error::new(std::io::ErrorKind::InvalidData, err))?;
    let Some(temp) = window_state_temp_path(path) else {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "window state path has no parent",
        ));
    };

    std::fs::create_dir_all(parent)?;
    std::fs::write(&temp, json.as_bytes())?;
    if let Err(err) = std::fs::rename(&temp, path) {
        let _ = std::fs::remove_file(&temp);
        return Err(err);
    }
    Ok(())
}

/// Close-time write: always lands, even though the tracker is already marked
/// closed. Serialized with the debounce writer so this is the last write.
fn write_window_state_now(path: &Path, state: &WindowState) -> std::io::Result<()> {
    let _guard = WINDOW_STATE_WRITE_LOCK
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    write_window_state_file(path, state)
}

/// Debounced write: the closed check is performed while holding the same lock
/// as the close-time write, so a debounce that wins the race before close still
/// lands first and a late one is dropped.
fn write_window_state_if_open(
    tracker: &WindowStateTracker,
    path: &Path,
    state: &WindowState,
) -> std::io::Result<()> {
    let _guard = WINDOW_STATE_WRITE_LOCK
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    if tracker.is_closed() {
        return Ok(());
    }
    write_window_state_file(path, state)
}

struct WindowStateTrackerInner {
    revision: u64,
    pending: Option<WindowState>,
    last_normal: Option<WindowState>,
    writing: bool,
    closed: bool,
}

/// Owns the debounce state for window geometry. Geometry is recorded on every
/// resize/move event, but only the last value of a burst is written to disk.
struct WindowStateTracker {
    path: Option<PathBuf>,
    inner: Mutex<WindowStateTrackerInner>,
}

type SharedWindowStateTracker = Arc<WindowStateTracker>;

impl WindowStateTracker {
    fn new(path: Option<PathBuf>) -> Self {
        Self {
            path,
            inner: Mutex::new(WindowStateTrackerInner {
                revision: 0,
                pending: None,
                last_normal: None,
                writing: false,
                closed: false,
            }),
        }
    }

    fn set_last_normal(&self, state: Option<WindowState>) {
        let mut inner = self
            .inner
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        inner.last_normal = state;
    }

    fn is_closed(&self) -> bool {
        self.inner
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .closed
    }
}

fn record_window_geometry_inner(
    tracker: &SharedWindowStateTracker,
    state: WindowState,
    schedule_writer: bool,
) {
    if state.maximized || !valid_window_dimensions(state.width, state.height) {
        return;
    }

    let mut inner = tracker
        .inner
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    if inner.closed {
        return;
    }
    inner.last_normal = Some(state);
    if tracker.path.is_none() {
        return;
    }
    inner.revision = inner.revision.wrapping_add(1);
    inner.pending = Some(state);
    if inner.writing || !schedule_writer {
        return;
    }
    inner.writing = true;
    let revision = inner.revision;
    drop(inner);

    let tracker = Arc::clone(tracker);
    std::thread::spawn(move || debounce_write_window_state(tracker, revision));
}

fn record_window_snapshot(
    tracker: &SharedWindowStateTracker,
    snapshot: WindowSnapshot,
    schedule_writer: bool,
) {
    // Minimized windows report bare (often off-screen / zero) geometry after
    // tao clears MAXIMIZED; recording it would overwrite the last normal state.
    if snapshot.minimized || snapshot.maximized {
        return;
    }
    let Some(state) = snapshot.normal_state() else {
        return;
    };
    record_window_geometry_inner(tracker, state, schedule_writer);
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum DebounceStep {
    /// The tracker is closed or has no work left; the writer thread can exit.
    Stop,
    /// A newer revision arrived while waiting; restart the debounce window.
    Wait,
    /// One state was written, but more arrived during the write.
    Wrote,
}

/// One debounce cycle. State is snapshotted under the inner lock, then the
/// write callback runs with no inner lock held. `writing` stays true across the
/// callback so concurrent record events only update `pending` and never spawn a
/// second writer.
fn debounce_step<F>(
    tracker: &WindowStateTracker,
    seen_revision: &mut u64,
    writer: &mut F,
) -> DebounceStep
where
    F: FnMut(&Path, &WindowState) -> std::io::Result<()>,
{
    let work = {
        let mut inner = tracker
            .inner
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        if inner.closed {
            inner.writing = false;
            return DebounceStep::Stop;
        }
        if inner.revision != *seen_revision {
            *seen_revision = inner.revision;
            None
        } else {
            match inner.pending.take() {
                Some(state) => Some(state),
                None => {
                    inner.writing = false;
                    return DebounceStep::Stop;
                }
            }
        }
    };

    let Some(state) = work else {
        return DebounceStep::Wait;
    };
    if let Some(path) = tracker.path.as_deref() {
        if let Err(err) = writer(path, &state) {
            slog(&format!("window-state: debounced write failed: {}", err));
        }
    }

    let mut inner = tracker
        .inner
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner());
    if inner.closed || inner.pending.is_none() {
        inner.writing = false;
        DebounceStep::Stop
    } else {
        *seen_revision = inner.revision;
        DebounceStep::Wrote
    }
}

fn debounce_write_window_state(tracker: SharedWindowStateTracker, mut revision: u64) {
    let writer_tracker = Arc::clone(&tracker);
    loop {
        std::thread::sleep(WINDOW_STATE_WRITE_DEBOUNCE);
        let mut writer = |path: &Path, state: &WindowState| {
            write_window_state_if_open(&writer_tracker, path, state)
        };
        match debounce_step(&tracker, &mut revision, &mut writer) {
            DebounceStep::Stop => return,
            DebounceStep::Wait | DebounceStep::Wrote => continue,
        }
    }
}

fn window_snapshot(window: &tauri::Window) -> WindowSnapshot {
    WindowSnapshot {
        outer_position: window.outer_position().ok().map(|position| (position.x, position.y)),
        inner_size: window.inner_size().ok().map(|size| (size.width, size.height)),
        maximized: window.is_maximized().unwrap_or(false),
        minimized: window.is_minimized().unwrap_or(false),
    }
}

fn record_window_event_geometry(
    tracker: &SharedWindowStateTracker,
    window: &tauri::Window,
) {
    record_window_snapshot(tracker, window_snapshot(window), true);
}

fn capture_window_state_from_snapshot(
    snapshot: WindowSnapshot,
    last_normal: Option<WindowState>,
) -> Option<WindowState> {
    if let Some(state) = snapshot.normal_state() {
        return Some(state);
    }

    // Maximized: keep the last normal geometry and restore the flag.
    // Minimized: tao has already cleared MAXIMIZED and reports unreliable
    // geometry, so the last normal geometry is the only trustworthy state.
    if let Some(last_normal) = last_normal {
        return Some(WindowState {
            maximized: snapshot.maximized,
            ..last_normal
        });
    }
    if snapshot.maximized {
        return Some(WindowState::default_geometry(true));
    }
    None
}

/// Capture and write in one close-time transaction: the snapshot is taken
/// under the inner lock, the file write happens after releasing it.
fn persist_window_state_snapshot(tracker: &WindowStateTracker, snapshot: WindowSnapshot) {
    let state = {
        let mut inner = tracker
            .inner
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        inner.closed = true;
        capture_window_state_from_snapshot(snapshot, inner.last_normal)
            .or_else(|| inner.pending.take())
            .or(inner.last_normal)
    };

    let (Some(path), Some(state)) = (tracker.path.as_deref(), state) else {
        return;
    };
    if let Err(err) = write_window_state_now(path, &state) {
        slog(&format!("window-state: close-time write failed: {}", err));
    }
}

fn persist_window_state_on_close(tracker: &WindowStateTracker, window: &tauri::Window) {
    persist_window_state_snapshot(tracker, window_snapshot(window));
}

fn restore_window_geometry(window: &tauri::Window, tracker: &WindowStateTracker) {
    let saved = tracker.path.as_deref().and_then(load_window_state);
    let monitors = monitor_bounds(window);
    let restored = resolve_window_state(saved, &monitors);

    if restored.from_saved {
        if let (Some(x), Some(y)) = (restored.x, restored.y) {
            if let Err(err) = window.set_position(tauri::PhysicalPosition::new(x, y)) {
                slog(&format!("window-state: restore position failed: {}", err));
            }
        }
        if let Err(err) =
            window.set_size(tauri::PhysicalSize::new(restored.width, restored.height))
        {
            slog(&format!("window-state: restore size failed: {}", err));
        }
        if restored.maximized {
            if let Err(err) = window.maximize() {
                slog(&format!("window-state: restore maximize failed: {}", err));
            }
        }
        tracker.set_last_normal(Some(WindowState {
            x: restored.x,
            y: restored.y,
            width: restored.width,
            height: restored.height,
            maximized: false,
        }));
    } else {
        tracker.set_last_normal(None);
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
// Desktop IPC bridge
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
struct IpcErrorPayload {
    code: String,
    message: String,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
struct IpcResponse {
    status: u16,
    #[serde(default)]
    content_type: String,
    #[serde(default)]
    body: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    encoding: Option<String>,
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct IpcRequest {
    method: String,
    path: String,
    #[serde(default)]
    query: Option<BTreeMap<String, String>>,
    #[serde(default)]
    json: Option<serde_json::Value>,
    #[serde(default)]
    form: Option<IpcForm>,
    #[serde(default)]
    timeout_ms: Option<u64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct IpcForm {
    #[serde(default)]
    fields: BTreeMap<String, String>,
    #[serde(default)]
    file: Option<IpcFile>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct IpcFile {
    name: String,
    #[serde(default)]
    content_type: Option<String>,
    base64: String,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct CallFrame<'a> {
    op: &'static str,
    id: &'a str,
    method: &'a str,
    path: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    query: Option<&'a BTreeMap<String, String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    json: Option<&'a serde_json::Value>,
    #[serde(skip_serializing_if = "Option::is_none")]
    form: Option<&'a IpcForm>,
    #[serde(skip_serializing_if = "Option::is_none")]
    timeout_ms: Option<u64>,
}

#[derive(Debug)]
enum WorkerMessage {
    Ready { protocol: u32, pid: Option<u32> },
    Result { id: String, response: IpcResponse },
    Error { id: String, error: IpcErrorPayload },
}

fn ipc_error(code: &str, message: impl Into<String>) -> IpcErrorPayload {
    IpcErrorPayload {
        code: code.to_string(),
        message: message.into(),
    }
}

fn validate_ipc_path(path: &str) -> Result<(), IpcErrorPayload> {
    // A literal prefix is not enough: `/api/../health` normalises to `/health`
    // inside the ASGI transport, so dot segments would escape the API namespace.
    let has_dot_segment = path.split('/').any(|segment| segment == ".." || segment == ".");
    if path.starts_with("/api/") && !has_dot_segment {
        Ok(())
    } else {
        Err(ipc_error(
            "IPC_INVALID_PATH",
            "path must start with /api/ and contain no dot segments",
        ))
    }
}

fn effective_timeout(method: &str, path: &str, override_ms: Option<u64>) -> Duration {
    match override_ms {
        Some(ms) => Duration::from_millis(ms.max(1)),
        None if method.eq_ignore_ascii_case("POST") && path == IPC_UPLOAD_PATH => {
            IPC_UPLOAD_TIMEOUT
        }
        None => IPC_DEFAULT_TIMEOUT,
    }
}

fn encode_frame<T: Serialize>(value: &T) -> Result<Vec<u8>, String> {
    let mut bytes = serde_json::to_vec(value).map_err(|err| err.to_string())?;
    bytes.push(b'\n');
    Ok(bytes)
}

fn parse_worker_line(line: &str) -> Result<WorkerMessage, String> {
    let value: serde_json::Value =
        serde_json::from_str(line).map_err(|err| format!("invalid JSON frame: {}", err))?;
    let op = value
        .get("op")
        .and_then(serde_json::Value::as_str)
        .ok_or_else(|| "frame is missing string field 'op'".to_string())?;
    match op {
        "ready" => {
            let protocol = value
                .get("protocol")
                .and_then(serde_json::Value::as_u64)
                .ok_or_else(|| "ready frame is missing numeric field 'protocol'".to_string())?;
            let pid = value
                .get("pid")
                .and_then(serde_json::Value::as_u64)
                .map(|pid| pid as u32);
            Ok(WorkerMessage::Ready {
                protocol: protocol as u32,
                pid,
            })
        }
        "result" => {
            let id = value
                .get("id")
                .and_then(serde_json::Value::as_str)
                .ok_or_else(|| "result frame is missing string field 'id'".to_string())?
                .to_string();
            let status = value
                .get("status")
                .and_then(serde_json::Value::as_u64)
                .ok_or_else(|| "result frame is missing numeric field 'status'".to_string())?;
            let status = u16::try_from(status)
                .map_err(|_| "result frame status is out of range".to_string())?;
            let content_type = value
                .get("contentType")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("")
                .to_string();
            let body = value
                .get("body")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("")
                .to_string();
            let encoding = value
                .get("encoding")
                .and_then(serde_json::Value::as_str)
                .map(str::to_string);
            Ok(WorkerMessage::Result {
                id,
                response: IpcResponse {
                    status,
                    content_type,
                    body,
                    encoding,
                },
            })
        }
        "error" => {
            let id = value
                .get("id")
                .and_then(serde_json::Value::as_str)
                .ok_or_else(|| "error frame is missing string field 'id'".to_string())?
                .to_string();
            let error = value
                .get("error")
                .ok_or_else(|| "error frame is missing 'error'".to_string())?;
            let code = error
                .get("code")
                .and_then(serde_json::Value::as_str)
                .ok_or_else(|| "error frame is missing string field 'code'".to_string())?;
            let message = error
                .get("message")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("")
                .to_string();
            Ok(WorkerMessage::Error {
                id,
                error: IpcErrorPayload {
                    code: code.to_string(),
                    message,
                },
            })
        }
        other => Err(format!("unknown worker frame op '{}'", other)),
    }
}

fn base64_decoded_len(input: &str) -> Option<usize> {
    if input.is_empty() {
        return Some(0);
    }
    if input.len() % 4 != 0 {
        return None;
    }
    let padding = input
        .bytes()
        .rev()
        .take_while(|byte| *byte == b'=')
        .count();
    if padding > 2 {
        return None;
    }
    Some(input.len() / 4 * 3 - padding)
}

fn validate_health_payload(status: u16, body_text: &str) -> Result<bool, String> {
    if !(200..300).contains(&status) {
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
    Ok(true)
}

fn ipc_bridge(state: &SharedBackendState) -> IpcBridge {
    state.lock().unwrap().ipc.clone()
}

fn complete_pending(bridge: &IpcBridge, id: &str, completion: IpcCompletion) -> bool {
    let pending = bridge.pending.lock().unwrap().get(id).cloned();
    let Some(pending) = pending else {
        return false;
    };
    let mut slot = pending.slot.lock().unwrap();
    if slot.is_none() {
        *slot = Some(completion);
    }
    drop(slot);
    pending.cv.notify_all();
    true
}

fn cancel_pending(bridge: &IpcBridge, id: &str, code: &str, message: &str) -> bool {
    let pending = bridge.pending.lock().unwrap().remove(id);
    let Some(pending) = pending else {
        return false;
    };
    let mut slot = pending.slot.lock().unwrap();
    if slot.is_none() {
        *slot = Some(IpcCompletion::Error(ipc_error(code, message)));
    }
    drop(slot);
    pending.cv.notify_all();
    true
}

fn fail_all_pending(bridge: &IpcBridge, code: &str, message: &str) {
    let pending: Vec<Arc<PendingRequest>> = bridge
        .pending
        .lock()
        .unwrap()
        .drain()
        .map(|(_, pending)| pending)
        .collect();
    for pending in pending {
        let mut slot = pending.slot.lock().unwrap();
        if slot.is_none() {
            *slot = Some(IpcCompletion::Error(ipc_error(code, message)));
        }
        drop(slot);
        pending.cv.notify_all();
    }
    bridge.exited.store(true, Ordering::Release);
    *bridge.stdin.lock().unwrap() = None;
    let (lock, cv) = &*bridge.ready;
    let mut ready = lock.lock().unwrap();
    if ready.is_none() {
        *ready = Some(Err(message.to_string()));
    }
    drop(ready);
    cv.notify_all();
}

fn write_frame(bridge: &IpcBridge, bytes: &[u8]) -> Result<(), IpcErrorPayload> {
    let mut stdin = bridge.stdin.lock().unwrap();
    let Some(stdin) = stdin.as_mut() else {
        return Err(ipc_error("BACKEND_EXITED", "backend worker is not running"));
    };
    stdin
        .write_all(bytes)
        .and_then(|_| stdin.flush())
        .map_err(|err| {
            ipc_error(
                "BACKEND_EXITED",
                format!("failed to write to backend worker: {}", err),
            )
        })
}

fn send_worker_frame<T: Serialize>(bridge: &IpcBridge, value: &T) -> Result<(), IpcErrorPayload> {
    let bytes = encode_frame(value).map_err(|err| ipc_error("IPC_INTERNAL", err))?;
    // Refuse locally instead of letting the worker abort with exit code 3.
    if bytes.len() > IPC_MAX_FRAME_BYTES {
        return Err(ipc_error("IPC_TOO_LARGE", "request frame exceeds 32 MiB"));
    }
    write_frame(bridge, &bytes)
}

fn handle_worker_message(state: &SharedBackendState, bridge: &IpcBridge, line: &str) {
    match parse_worker_line(line) {
        Ok(WorkerMessage::Ready { protocol, pid }) => {
            push_log(
                state,
                format!("[backend:ipc] ready protocol={} pid={:?}", protocol, pid),
            );
            let (lock, cv) = &*bridge.ready;
            let mut ready = lock.lock().unwrap();
            if ready.is_none() {
                *ready = Some(if protocol == IPC_PROTOCOL_VERSION {
                    Ok(())
                } else {
                    Err(format!("unsupported IPC protocol {}", protocol))
                });
            }
            drop(ready);
            cv.notify_all();
        }
        Ok(WorkerMessage::Result { id, response }) => {
            complete_pending(bridge, &id, IpcCompletion::Result(response));
        }
        Ok(WorkerMessage::Error { id, error }) => {
            complete_pending(bridge, &id, IpcCompletion::Error(error));
        }
        Err(err) => push_log(state, format!("[backend:ipc] invalid frame: {}", err)),
    }
}

fn read_worker_stdout(pipe: ChildStdout, state: SharedBackendState) {
    std::thread::spawn(move || {
        let bridge = ipc_bridge(&state);
        let reader = BufReader::new(pipe);
        for line in reader.lines() {
            match line {
                Ok(line) => handle_worker_message(&state, &bridge, line.trim_end_matches('\r')),
                Err(err) => {
                    push_log(
                        &state,
                        format!("[backend:ipc] failed to read frame: {}", err),
                    );
                    break;
                }
            }
        }
        fail_all_pending(&bridge, "BACKEND_EXITED", "backend worker exited");
    });
}

fn wait_for_ready(bridge: &IpcBridge, timeout: Duration) -> Result<(), String> {
    let (lock, cv) = &*bridge.ready;
    let deadline = Instant::now() + timeout;
    let mut ready = lock.lock().unwrap();
    loop {
        if let Some(result) = ready.as_ref() {
            return result.clone();
        }
        let now = Instant::now();
        if now >= deadline {
            return Err(format!(
                "backend worker did not report ready within {} s",
                timeout.as_secs()
            ));
        }
        let (next, _) = cv.wait_timeout(ready, deadline - now).unwrap();
        ready = next;
    }
}

fn check_upload_limits(request: &IpcRequest) -> Result<(), IpcErrorPayload> {
    if request.json.is_some() && request.form.is_some() {
        return Err(ipc_error(
            "IPC_INTERNAL",
            "json and form are mutually exclusive",
        ));
    }
    if let Some(file) = request.form.as_ref().and_then(|form| form.file.as_ref()) {
        let decoded = base64_decoded_len(&file.base64).ok_or_else(|| {
            ipc_error("IPC_INTERNAL", "form.file.base64 has an invalid length")
        })?;
        if decoded > IPC_MAX_UPLOAD_BYTES {
            return Err(ipc_error("IPC_TOO_LARGE", "decoded upload exceeds 24 MiB"));
        }
    }
    Ok(())
}

fn ipc_call(
    state: &SharedBackendState,
    id: String,
    request: IpcRequest,
    allow_health: bool,
) -> Result<IpcResponse, IpcErrorPayload> {
    if !allow_health {
        validate_ipc_path(&request.path)?;
    }
    check_upload_limits(&request)?;
    let bridge = ipc_bridge(state);
    if bridge.exited.load(Ordering::Acquire) {
        return Err(ipc_error("BACKEND_EXITED", "backend worker is not running"));
    }
    // A cancel may arrive before the command thread registers this id.
    if bridge.cancelled.lock().unwrap().remove(&id) {
        return Err(ipc_error("IPC_CANCELLED", "request cancelled"));
    }
    let pending = Arc::new(PendingRequest {
        slot: Mutex::new(None),
        cv: Condvar::new(),
    });
    {
        let mut map = bridge.pending.lock().unwrap();
        if map.contains_key(&id) {
            return Err(ipc_error("IPC_INTERNAL", "duplicate request id"));
        }
        map.insert(id.clone(), Arc::clone(&pending));
    }
    // A cancel that lands between the first check and this registration is only
    // recorded in `cancelled`; without this second look it would be lost and the
    // aborted request would still run to completion and report success.
    if bridge.cancelled.lock().unwrap().remove(&id) {
        bridge.pending.lock().unwrap().remove(&id);
        return Err(ipc_error("IPC_CANCELLED", "request cancelled"));
    }
    let timeout = effective_timeout(&request.method, &request.path, request.timeout_ms);
    let frame = CallFrame {
        op: "call",
        id: &id,
        method: &request.method,
        path: &request.path,
        query: request.query.as_ref(),
        json: request.json.as_ref(),
        form: request.form.as_ref(),
        timeout_ms: request.timeout_ms,
    };
    if let Err(err) = send_worker_frame(&bridge, &frame) {
        bridge.pending.lock().unwrap().remove(&id);
        return Err(err);
    }

    let deadline = Instant::now() + timeout;
    let mut slot = pending.slot.lock().unwrap();
    loop {
        if let Some(completion) = slot.clone() {
            drop(slot);
            bridge.pending.lock().unwrap().remove(&id);
            return match completion {
                IpcCompletion::Result(response) => Ok(response),
                IpcCompletion::Error(error) => Err(error),
            };
        }
        let now = Instant::now();
        if now >= deadline {
            drop(slot);
            let _ = send_worker_frame(&bridge, &serde_json::json!({"op": "cancel", "id": id}));
            if bridge.pending.lock().unwrap().remove(&id).is_none() {
                // A concurrent ipc_cancel owns this id now.
                let slot = pending.slot.lock().unwrap();
                if let Some(completion) = slot.clone() {
                    return match completion {
                        IpcCompletion::Result(response) => Ok(response),
                        IpcCompletion::Error(error) => Err(error),
                    };
                }
            }
            return Err(ipc_error(
                "IPC_TIMEOUT",
                format!("request timed out after {} ms", timeout.as_millis()),
            ));
        }
        let (next, _) = pending.cv.wait_timeout(slot, deadline - now).unwrap();
        slot = next;
    }
}

fn ipc_cancel_internal(state: &SharedBackendState, id: &str) {
    let bridge = ipc_bridge(state);
    if cancel_pending(&bridge, id, "IPC_CANCELLED", "request cancelled") {
        let _ = send_worker_frame(&bridge, &serde_json::json!({"op": "cancel", "id": id}));
        return;
    }
    // Remember a cancel that beat the ipc_send command to the bridge.
    let mut cancelled = bridge.cancelled.lock().unwrap();
    if cancelled.len() >= 256 {
        cancelled.clear();
    }
    cancelled.insert(id.to_string());
}

fn check_backend_health_internal(state: &SharedBackendState) -> bool {
    let bridge = ipc_bridge(state);
    if bridge.exited.load(Ordering::Acquire) {
        return false;
    }
    let id = format!(
        "health-{}",
        bridge.next_id.fetch_add(1, Ordering::Relaxed) + 1
    );
    let request = IpcRequest {
        method: "GET".to_string(),
        path: "/health".to_string(),
        query: None,
        json: None,
        form: None,
        timeout_ms: Some(1500),
    };
    matches!(
        ipc_call(state, id, request, true),
        Ok(response) if validate_health_payload(response.status, &response.body).is_ok()
    )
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
    #[cfg_attr(not(target_os = "windows"), allow(unused_mut))]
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
    Ok(child)
}

#[cfg(unix)]
fn kill_process_group(process_group: u32) {
    // spawn_owned_process makes the child its own group leader, so the group
    // id equals its pid. Killing the group replaces the removed supervisor's
    // cleanup and also reaps any helpers the worker may have spawned.
    extern "C" {
        fn killpg(pgrp: i32, sig: i32) -> i32;
    }
    const SIGKILL: i32 = 9;
    unsafe {
        killpg(process_group as i32, SIGKILL);
    }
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
        // Unix kills the worker's process group; Windows termination above
        // kills all job descendants, even if the worker has already exited.
        #[cfg(unix)]
        kill_process_group(child.id());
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

fn backend_exit_outcome(status: ExitStatus) -> (Option<i32>, Option<String>) {
    // The worker is a direct child; its stdout is the protocol pipe, so exit
    // diagnostics come from the process status and the stderr log ring.
    (status.code(), None)
}

fn sync_child_state(state: &SharedBackendState) {
    let mut locked = state.lock().unwrap();
    let result = match locked.child.as_mut() {
        Some(child) => child.try_wait(),
        None => return,
    };

    match result {
        Ok(Some(status)) => {
            let (code, error) = backend_exit_outcome(status);
            fail_all_pending(&locked.ipc, "BACKEND_EXITED", "backend worker exited");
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
    has_child: bool,
    last_exit_code: Option<i32>,
    last_error: Option<String>,
) -> (&'static str, Option<String>) {
    if has_child {
        return (
            "starting",
            Some("Desktop 已启动本地后端进程，等待 IPC ready".to_string()),
        );
    }

    if let Some(message) = last_error {
        return ("error", Some(message));
    }

    if let Some(code) = last_exit_code {
        return (
            "error",
            Some(format!("Desktop 启动的后端已退出，exit code {:?}", code)),
        );
    }

    ("stopped", Some("后端未运行（Desktop IPC）".to_string()))
}

fn spawn_backend(state: &SharedBackendState) -> Result<Child, String> {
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

    let command_for_log = format!("{} -u -m app.ipc_worker", python_exe.display());
    let cwd_for_log = backend_dir.display().to_string();

    let mut cmd = Command::new(&python_exe);
    cmd.args(["-u", "-m", "app.ipc_worker"])
        .env("ZHIFAN_DESKTOP_MODE", "1")
        .current_dir(&backend_dir)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    match spawn_owned_process(state, &mut cmd) {
        Ok(child) => {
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

fn request_shutdown(bridge: &IpcBridge) {
    let _ = send_worker_frame(bridge, &serde_json::json!({"op": "shutdown"}));
    // Closing stdin also releases a worker blocked in readline.
    *bridge.stdin.lock().unwrap() = None;
}

fn wait_for_child_exit(state: &SharedBackendState, timeout: Duration) -> Result<bool, String> {
    let deadline = Instant::now() + timeout;
    loop {
        let status = {
            let mut locked = state.lock().map_err(|err| err.to_string())?;
            match locked.child.as_mut() {
                Some(child) => child.try_wait().map_err(|err| err.to_string())?,
                None => return Ok(false),
            }
        };
        match status {
            Some(_) => return Ok(true),
            None if Instant::now() >= deadline => return Ok(false),
            None => std::thread::sleep(Duration::from_millis(50)),
        }
    }
}

fn force_kill_child(state: &SharedBackendState) -> Result<(), String> {
    #[cfg(target_os = "windows")]
    {
        let mut locked = state.lock().map_err(|err| err.to_string())?;
        if !locked.job.0.is_null() {
            unsafe {
                winapi::um::jobapi2::TerminateJobObject(locked.job.0, 1);
            }
        }
    }
    #[cfg(not(target_os = "windows"))]
    {
        let mut locked = state.lock().map_err(|err| err.to_string())?;
        if let Some(child) = locked.child.as_mut() {
            let _ = child.kill();
        }
    }
    Ok(())
}

fn shutdown_and_terminate(state: &SharedBackendState) -> Result<bool, String> {
    let bridge = ipc_bridge(state);
    request_shutdown(&bridge);
    if !wait_for_child_exit(state, IPC_STOP_TIMEOUT)? {
        force_kill_child(state)?;
    }
    let mut locked = state.lock().map_err(|err| err.to_string())?;
    terminate_owned_backend(&mut locked)
}

fn start_backend_internal(state: &SharedBackendState) -> Result<String, String> {
    let lifecycle = state
        .lock()
        .map_err(|err| err.to_string())?
        .lifecycle
        .clone();
    let _operation = lifecycle.lock().map_err(|err| err.to_string())?;
    sync_child_state(state);

    let bridge = {
        let mut locked = state.lock().map_err(|err| err.to_string())?;
        if locked.child.is_some() {
            return Ok("Backend already running".to_string());
        }
        if locked.start_in_progress {
            return Ok("Backend starting".to_string());
        }
        locked.start_in_progress = true;
        locked.last_exit_code = None;
        locked.last_health_error = None;
        clear_last_error(&mut locked);
        locked.ipc.clone()
    };

    *bridge.stdin.lock().unwrap() = None;
    bridge.pending.lock().unwrap().clear();
    bridge.cancelled.lock().unwrap().clear();
    bridge.exited.store(false, Ordering::Release);
    *bridge.ready.0.lock().unwrap() = None;

    let result = (|| -> Result<(), String> {
        let mut child = spawn_backend(state)?;
        let child_id = child.id();
        let stdin = child.stdin.take();
        let stdout = child.stdout.take();
        let stderr = child.stderr.take();
        *bridge.stdin.lock().unwrap() = stdin;
        {
            let mut locked = state.lock().map_err(|err| err.to_string())?;
            locked.child = Some(child);
            push_log_locked(&mut locked, "[backend] Worker spawned (IPC)");
        }
        if let Some(stdout) = stdout {
            read_worker_stdout(stdout, Arc::clone(state));
        }
        if let Some(stderr) = stderr {
            read_pipe_lines(stderr, "stderr", Arc::clone(state));
        }
        watch_backend_exit(state, child_id);
        wait_for_ready(&bridge, IPC_READY_TIMEOUT)
    })();

    if let Ok(mut locked) = state.lock() {
        locked.start_in_progress = false;
    }

    match result {
        Ok(()) => {
            push_log(state, "[backend] Worker ready (IPC)");
            Ok("Backend started".to_string())
        }
        Err(err) => {
            let message = format!("BACKEND_START_FAILED: Backend failed to start: {}", err);
            push_log(state, format!("[backend] ERROR: {}", message));
            if let Err(cleanup_err) = shutdown_and_terminate(state) {
                push_log(
                    state,
                    format!("[backend] Failed to clean up start failure: {}", cleanup_err),
                );
            }
            bridge.exited.store(true, Ordering::Release);
            Err(set_last_error(state, message))
        }
    }
}

fn stop_backend_internal(state: &SharedBackendState) -> Result<String, String> {
    let lifecycle = state
        .lock()
        .map_err(|err| err.to_string())?
        .lifecycle
        .clone();
    let _operation = lifecycle.lock().map_err(|err| err.to_string())?;
    let had_child = state
        .lock()
        .map_err(|err| err.to_string())?
        .child
        .is_some();
    if !had_child {
        return Ok("Backend already stopped".to_string());
    }

    let stopped = shutdown_and_terminate(state)?;
    if stopped {
        let mut locked = state.lock().map_err(|err| err.to_string())?;
        locked.last_exit_code = None;
        locked.last_health_error = None;
        clear_last_error(&mut locked);
        push_log_locked(&mut locked, "[backend] Desktop IPC worker stopped");
        return Ok("Backend stopped".to_string());
    }

    Ok("Backend already stopped".to_string())
}

fn kill_backend(state: &SharedBackendState) {
    let lifecycle = state.lock().unwrap().lifecycle.clone();
    let _operation = lifecycle.lock().unwrap();
    match shutdown_and_terminate(state) {
        Ok(stopped) => {
            if stopped {
                let mut locked = state.lock().unwrap();
                locked.last_exit_code = None;
                locked.last_health_error = None;
                clear_last_error(&mut locked);
            }
            push_log(state, "[cleanup] Desktop process tree stopped");
        }
        Err(err) => {
            push_log(state, format!("[cleanup] {}", err));
            if let Ok(mut locked) = state.lock() {
                locked.last_error = Some(err);
            }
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
fn check_backend_health(
    state: tauri::State<'_, SharedBackendState>,
    port: u16,
) -> Result<bool, String> {
    // The frontend still passes a port; IPC has no port to probe.
    let _ = port;
    Ok(check_backend_health_internal(state.inner()))
}

#[tauri::command]
fn ipc_send(
    state: tauri::State<'_, SharedBackendState>,
    id: String,
    request: IpcRequest,
) -> Result<IpcResponse, IpcErrorPayload> {
    ipc_call(state.inner(), id, request, false)
}

#[tauri::command]
fn ipc_cancel(state: tauri::State<'_, SharedBackendState>, id: String) -> Result<(), String> {
    ipc_cancel_internal(state.inner(), &id);
    Ok(())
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

    let healthy = has_child && check_backend_health_internal(state.inner());
    let last_health_error = if has_child && !healthy {
        Some("backend IPC health check failed".to_string())
    } else {
        None
    };
    {
        let mut locked = state.lock().map_err(|err| err.to_string())?;
        locked.last_health_error = last_health_error.clone();
    }

    let (status, message) = if healthy {
        (
            "running",
            Some("Desktop 本地后端通过 IPC 运行".to_string()),
        )
    } else {
        derive_backend_status(has_child, last_exit_code, last_error.clone())
    };

    // Kept for frontend field compatibility. No business port exists in IPC
    // mode, so this only reports reachability through the worker.
    let port_in_use = healthy;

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
        ipc: IpcBridge::default(),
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
    let window_state_path = window_state_path();
    if let Some(path) = window_state_path.as_deref() {
        cleanup_stale_window_state_temp(path);
    }
    let window_tracker = Arc::new(WindowStateTracker::new(window_state_path));
    let tracker_for_setup = Arc::clone(&window_tracker);
    let tracker_for_events = Arc::clone(&window_tracker);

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

            // --- 3. Restore remembered geometry, then show and focus ---
            // Restoring uses physical pixels, so it is only applied when the
            // persisted state was validated against the current monitors;
            // otherwise the window keeps the tauri.conf (logical) defaults.
            let window_handle = main_window.as_ref().window();
            restore_window_geometry(&window_handle, &tracker_for_setup);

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
            if matches!(
                event,
                tauri::WindowEvent::Resized(_) | tauri::WindowEvent::Moved(_)
            ) {
                record_window_event_geometry(&tracker_for_events, window);
            }
            let lifecycle_event = match event {
                tauri::WindowEvent::CloseRequested { .. } => {
                    slog(&format!(
                        "on_window_event: CloseRequested on '{}'",
                        window.label()
                    ));
                    persist_window_state_on_close(&tracker_for_events, window);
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
            get_backend_status,
            ipc_send,
            ipc_cancel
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

    fn test_state() -> SharedBackendState {
        Arc::new(Mutex::new(BackendState {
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
            ipc: IpcBridge::default(),
            #[cfg(target_os = "windows")]
            job: RawHandle(std::ptr::null_mut()),
        }))
    }

    #[cfg(target_os = "windows")]
    fn lifecycle_test_state() -> SharedBackendState {
        let state = test_state();
        let job = create_kill_on_close_job(&state);
        assert!(!job.is_null(), "test Job Object must be available");
        state.lock().unwrap().job = RawHandle(job);
        state
    }

    #[cfg(not(target_os = "windows"))]
    fn lifecycle_test_state() -> SharedBackendState {
        test_state()
    }

    fn test_python() -> PathBuf {
        if let Some(path) = std::env::var_os("ZHIFAN_TEST_PYTHON") {
            return PathBuf::from(path);
        }
        let backend = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../backend");
        #[cfg(target_os = "windows")]
        let python = backend.join(".venv/Scripts/python.exe");
        #[cfg(not(target_os = "windows"))]
        let python = backend.join(".venv/bin/python");
        assert!(python.is_file(), "canonical backend/.venv is required");
        python
    }

    fn register_pending(bridge: &IpcBridge, id: &str) -> Arc<PendingRequest> {
        let pending = Arc::new(PendingRequest {
            slot: Mutex::new(None),
            cv: Condvar::new(),
        });
        bridge
            .pending
            .lock()
            .unwrap()
            .insert(id.to_string(), Arc::clone(&pending));
        pending
    }

    fn ok_response(status: u16) -> IpcCompletion {
        IpcCompletion::Result(IpcResponse {
            status,
            content_type: "application/json".to_string(),
            body: "{}".to_string(),
            encoding: None,
        })
    }

    mod cases;
}
