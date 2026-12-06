mod diagnostics;
mod explainer_artifact;
mod explainer_html;

use diagnostics::DiagEvent;
use std::collections::{BTreeMap, HashMap, HashSet, VecDeque};
use std::io::{BufRead, BufReader, Read, Write as IoWrite};
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, ExitStatus, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Condvar, Mutex, TryLockError};
use std::time::{Duration, Instant};
use serde::{Deserialize, Serialize};
use tauri::Manager;

const MAX_LOG_LINES: usize = 200;
const IPC_PROTOCOL_VERSION: u32 = 1;
const IPC_READY_TIMEOUT: Duration = Duration::from_secs(30);
// The ceiling for a call that declared no `timeout_ms` of its own. It is a
// fallback, not a backend budget: the slowest work that declares nothing is one
// model call whose HTTP timeout is 30 s, so the fallback sits above it with room
// for local overhead. Routes whose backend budget is larger pass `timeout_ms`
// from their client (`frontend/src/lib/request-timeouts.ts`): a transport limit
// equal to the backend's own budget is a limit that always fires (#149 R-02).
const IPC_DEFAULT_TIMEOUT: Duration = Duration::from_secs(60);
const IPC_UPLOAD_TIMEOUT: Duration = Duration::from_secs(180);
const IPC_UPLOAD_PATH: &str = "/api/documents/upload";
const IPC_MAX_UPLOAD_BYTES: usize = 24 * 1024 * 1024;
const IPC_MAX_FRAME_BYTES: usize = 32 * 1024 * 1024;
// Bounded convergence on the python side costs real time: it writes each run's
// terminal state, then cancels and closes every runtime (each step clamped to
// what is left of its own budget, ``SHUTDOWN_BUDGET_SECONDS`` in
// ``backend/app/ipc_worker.py``). This window has to be strictly longer than that
// budget, or a legitimate quit gets force-killed mid-convergence and leaves an
// isolated runtime child behind.
const IPC_STOP_TIMEOUT: Duration = Duration::from_secs(10);

// ---------------------------------------------------------------------------
// Bootstrap diagnostics
// ---------------------------------------------------------------------------
//
// Persisted diagnostics live in `diagnostics.rs`: an application log directory
// resolved by Tauri (`app_log_dir()`), a bounded rotate/retain lifecycle, and a
// static event allow-list so no raw error text, path or credential can reach
// disk. Detailed, human-readable diagnostics stay in the in-memory `logs` ring
// shown by the settings/debug UI and are never persisted.

/// Persist one static diagnostic event (no dynamic strings by construction).
fn diag(event: DiagEvent) {
    diagnostics::log(event);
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

/// The two run-loop facts that end the process.
///
/// `tauri::App::run` never returns: it hands control to the platform event loop
/// and exits the process with `std::process::exit` (tauri 2.11.3 `app.rs`). A
/// `diag(..)` call written after `.run()` is therefore unreachable, which is why
/// both facts below are recorded from **inside** the run callback, where the
/// event loop still delivers them before the process goes away.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum ExitChainEvent {
    /// The event loop accepted an exit request. Both `AppHandle::exit` and the
    /// platform destroying the last remaining window report it.
    ExitRequested,
    /// The event loop is being destroyed; `std::process::exit` follows.
    Exit,
}

fn exit_chain_diag(event: ExitChainEvent) -> DiagEvent {
    match event {
        ExitChainEvent::ExitRequested => DiagEvent::AppExitRequested,
        ExitChainEvent::Exit => DiagEvent::ProcessExit,
    }
}

/// Which exit-chain fact, if any, one run-loop event reports.
fn exit_chain_event(event: &tauri::RunEvent) -> Option<ExitChainEvent> {
    match event {
        tauri::RunEvent::ExitRequested { .. } => Some(ExitChainEvent::ExitRequested),
        tauri::RunEvent::Exit => Some(ExitChainEvent::Exit),
        _ => None,
    }
}

/// Map one exit-chain fact to the diagnostic to persist, or `None` when it is a
/// repeat of a request already recorded.
///
/// Tauri reports an exit request from two places — the programmatic
/// `AppHandle::exit` and "the last window was destroyed" — and one close can
/// reach both. One close is one exit request, so it is recorded once: the log
/// keeps one line per event instead of a count that depends on which internal
/// path happened to run.
fn exit_chain_record(event: ExitChainEvent, requested: &AtomicBool) -> Option<DiagEvent> {
    if event == ExitChainEvent::ExitRequested && requested.swap(true, Ordering::SeqCst) {
        return None;
    }
    Some(exit_chain_diag(event))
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
/// Version tag written into `window-state.json`.
///
/// `>= 2` marks a **mixed** record: `x`/`y` are device pixels (they identify the
/// monitor unambiguously), `width`/`height` are logical pixels (so the same
/// apparent size survives a DPI change). Files written before this tag existed
/// hold device pixels in all four fields and are still read back as such, so an
/// existing installation restores exactly as before.
const WINDOW_STATE_VERSION: u32 = 2;
/// Shipped logical window size; must stay in sync with `tauri.conf.json`
/// `app.windows[0].width/height` (pinned by `shipped_window_config_matches_*`).
const DEFAULT_WINDOW_WIDTH: u32 = 1200;
const DEFAULT_WINDOW_HEIGHT: u32 = 800;
/// Shipped logical minimum window size; must stay in sync with the window
/// config `minWidth`/`minHeight`, so a restore can never ask for a window the
/// OS itself refuses to create.
const MIN_WINDOW_WIDTH: u32 = 760;
const MIN_WINDOW_HEIGHT: u32 = 560;
const MAX_WINDOW_DIMENSION: u32 = 100_000;
/// Window background painted before the webview's first frame. Mirrors the
/// frontend page background token (`frontend/src/styles/globals.css`:
/// `--color-app-bg: #F8F8F7`) and the config `backgroundColor`, so a cold start
/// shows the neutral paper surface instead of a flash.
const WINDOW_BACKGROUND_COLOR: (u8, u8, u8, u8) = (0xF8, 0xF8, 0xF7, 0xFF);
/// Sanity bounds for a scale factor reported by the OS; anything outside is
/// treated as a broken reading and clamped rather than trusted.
const MIN_SCALE_FACTOR: f64 = 0.25;
const MAX_SCALE_FACTOR: f64 = 8.0;
// The title bar/top strip must be reachable. Requiring only the window body to
// overlap a monitor lets the taskbar (or the screen edge) cover the only way
// to drag the window back.
const TITLEBAR_STRIP_HEIGHT: i64 = 32;
const MIN_VISIBLE_TITLEBAR_WIDTH: i64 = 120;
const WINDOW_STATE_WRITE_DEBOUNCE: Duration = Duration::from_millis(400);

// Serializes the temp-file + rename sequence between the debounce thread and
// the close path. Both may be alive briefly at the same time.
static WINDOW_STATE_WRITE_LOCK: Mutex<()> = Mutex::new(());

/// Window geometry as remembered by the shell.
///
/// `x`/`y` are the **device pixels** of the outer position: global logical
/// coordinates are ambiguous on a mixed-DPI desktop (a 150 % monitor's logical
/// range overlaps its 100 % neighbour), so the physical position is what picks
/// the monitor again at startup.
///
/// `width`/`height` are the **logical** inner (client) size, so the window comes
/// back at the same apparent size on a display with a different scale factor.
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

/// ``from_saved`` is false when the persisted state was missing or rejected; the
/// caller then relocates the shipped/saved geometry instead of applying it.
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

/// One monitor as reported by the OS: device-pixel bounds plus the scale factor
/// used to convert the logical size in the state file into its pixels.
#[derive(Debug, Clone, Copy, PartialEq)]
struct MonitorGeometry {
    bounds: MonitorBounds,
    scale_factor: f64,
}

/// Unit of the persisted **size** fields; the position is always device pixels
/// (see [`WindowState`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum GeometryUnits {
    /// Logical (DPI-independent) client size: the current on-disk format.
    Logical,
    /// Raw device pixels: files written before `WINDOW_STATE_VERSION`.
    Physical,
}

/// A persisted geometry together with the unit its size is in.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct SavedWindowGeometry {
    state: WindowState,
    units: GeometryUnits,
}

/// Usable rectangle of a monitor (device pixels).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct WorkArea {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
}

/// Geometry that can be applied to a window (device pixels).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct PhysicalGeometry {
    x: i32,
    y: i32,
    width: u32,
    height: u32,
}

/// How a restore plan was derived. Pinned by the regression tests below; every
/// outcome ends with a visible window.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum RestoreOutcome {
    /// The saved position is still usable on an attached monitor.
    Saved,
    /// Saved data existed but its position was not usable (monitor unplugged,
    /// work area/size changed); the kept size is re-placed on a live monitor.
    Relocated,
    /// No usable saved data (missing, corrupt or unreachable); the shipped
    /// geometry is applied.
    ShippedDefault,
}

/// What `restore_window_geometry` applies before the window is shown.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct RestorePlan {
    /// Geometry to apply in device pixels; `None` keeps the config geometry
    /// (only when the platform reports no usable monitor at all).
    physical: Option<PhysicalGeometry>,
    /// The same geometry as a state record (device-pixel position, logical
    /// size), kept as the "last normal" state so a close while minimized or
    /// maximized writes back what is on screen.
    logical: Option<WindowState>,
    maximized: bool,
    outcome: RestoreOutcome,
}

/// A testable view of the window flags plus the two geometry calls. Keeping
/// this separate from `tauri::Window` lets the capture/record orchestration be
/// unit-tested without a real window.
///
/// `outer_position` is **device pixels** as reported by the OS (it selects the
/// monitor at restore time), `inner_size` is converted to **logical** pixels by
/// `window_snapshot` so the recorded size is DPI independent.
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

/// Structural validity of a *recorded* size: never below the shipped minimum,
/// never implausible. Sizes are logical pixels (`WindowSnapshot`).
fn valid_window_dimensions(width: u32, height: u32) -> bool {
    (MIN_WINDOW_WIDTH..=MAX_WINDOW_DIMENSION).contains(&width)
        && (MIN_WINDOW_HEIGHT..=MAX_WINDOW_DIMENSION).contains(&height)
}

/// Structural sanity of a *persisted* size. Deliberately looser than
/// [`valid_window_dimensions`]: a file with an undersized or oversized value is
/// clamped into the minimum size / work area instead of being thrown away.
fn plausible_saved_dimensions(width: u32, height: u32) -> bool {
    (1..=MAX_WINDOW_DIMENSION).contains(&width) && (1..=MAX_WINDOW_DIMENSION).contains(&height)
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

/// Decide whether a saved geometry is still usable at startup. Missing state,
/// invalid dimensions, a half-written position or a title bar that is not
/// reachable inside any supplied work area are all rejected
/// (``from_saved == false``).
///
/// The arithmetic is unit-agnostic: the caller passes the saved geometry and
/// every monitor converted into **one consistent space** (logical for current
/// files, device pixels for legacy ones). Accepted numbers are returned
/// unchanged in that same space.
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

/// On-disk shape of `window-state.json`.
///
/// `version` is the compatibility switch: current files carry
/// [`WINDOW_STATE_VERSION`] and hold logical pixels, older files have no tag and
/// hold raw device pixels (see [`GeometryUnits`]).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct WindowStateFile {
    #[serde(default)]
    version: u32,
    #[serde(default)]
    x: Option<i32>,
    #[serde(default)]
    y: Option<i32>,
    width: u32,
    height: u32,
    #[serde(default)]
    maximized: bool,
}

impl WindowStateFile {
    fn from_state(state: &WindowState) -> Self {
        Self {
            version: WINDOW_STATE_VERSION,
            x: state.x,
            y: state.y,
            width: state.width,
            height: state.height,
            maximized: state.maximized,
        }
    }

    fn state(&self) -> WindowState {
        WindowState {
            x: self.x,
            y: self.y,
            width: self.width,
            height: self.height,
            maximized: self.maximized,
        }
    }

    fn units(&self) -> GeometryUnits {
        if self.version >= WINDOW_STATE_VERSION {
            GeometryUnits::Logical
        } else {
            GeometryUnits::Physical
        }
    }
}

fn parse_window_state_file(text: &str) -> Option<WindowStateFile> {
    serde_json::from_str(text).ok()
}

/// Parse a state file into plain geometry. Only the state-file regression
/// tests need the unit-less view; production reads units through
/// [`load_saved_window_geometry`].
#[cfg(test)]
fn parse_window_state(text: &str) -> Option<WindowState> {
    parse_window_state_file(text).map(|file| file.state())
}

fn load_window_state_file(path: &Path) -> Option<WindowStateFile> {
    let text = std::fs::read_to_string(path).ok()?;
    parse_window_state_file(&text)
}

/// Legacy unit-less read used by the state-file regression tests.
#[cfg(test)]
fn load_window_state(path: &Path) -> Option<WindowState> {
    load_window_state_file(path).map(|file| file.state())
}

/// Read the persisted geometry together with the unit it was written in.
fn load_saved_window_geometry(path: &Path) -> Option<SavedWindowGeometry> {
    let file = load_window_state_file(path)?;
    Some(SavedWindowGeometry {
        state: file.state(),
        units: file.units(),
    })
}

fn monitor_geometries(window: &tauri::Window) -> Vec<MonitorGeometry> {
    match window.available_monitors() {
        Ok(monitors) => monitors
            .iter()
            .map(|monitor| {
                let position = monitor.position();
                let size = monitor.size();
                let work_area = monitor.work_area();
                MonitorGeometry {
                    bounds: MonitorBounds {
                        x: position.x,
                        y: position.y,
                        width: size.width,
                        height: size.height,
                        work_area_x: work_area.position.x,
                        work_area_y: work_area.position.y,
                        work_area_width: work_area.size.width,
                        work_area_height: work_area.size.height,
                    },
                    scale_factor: sane_scale_factor(monitor.scale_factor()),
                }
            })
            .collect(),
        Err(_) => {
            diag(DiagEvent::WindowStateMonitorsFailed);
            Vec::new()
        }
    }
}

/// Index of the platform primary monitor inside `monitors`; the first entry is
/// the fallback when the platform does not identify one.
fn primary_monitor_index(window: &tauri::Window, monitors: &[MonitorGeometry]) -> usize {
    let Ok(Some(primary)) = window.primary_monitor() else {
        return 0;
    };
    let position = primary.position();
    let size = primary.size();
    monitors
        .iter()
        .position(|monitor| {
            monitor.bounds.x == position.x
                && monitor.bounds.y == position.y
                && monitor.bounds.width == size.width
                && monitor.bounds.height == size.height
        })
        .unwrap_or(0)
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
    let json = serde_json::to_string(&WindowStateFile::from_state(state))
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
        if writer(path, &state).is_err() {
            diag(DiagEvent::WindowStatePersistFailed);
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

fn choose_logical_inner_size(
    gtk_logical_size: Option<(i32, i32)>,
    fallback_physical_size: Option<(u32, u32)>,
    scale_factor: f64,
) -> Option<(u32, u32)> {
    if let Some((width, height)) = gtk_logical_size {
        if let (Ok(w), Ok(h)) = (u32::try_from(width), u32::try_from(height)) {
            if w > 0 && h > 0 {
                return Some((w, h));
            }
        }
    }
    fallback_physical_size.map(|(width, height)| {
        (
            to_logical_size(width, scale_factor),
            to_logical_size(height, scale_factor),
        )
    })
}

#[cfg(target_os = "linux")]
fn window_logical_inner_size(window: &tauri::Window, scale_factor: f64) -> Option<(u32, u32)> {
    use gtk::prelude::GtkWindowExt;
    // On Linux GTK3 with CSD (e.g. Wayland/WSLg), tao's `window.inner_size()`
    // reflects `GdkEventConfigure::size()`, which includes CSD shadows and
    // headerbar, while `window.set_size()` calls `gtk_window_resize()` in
    // content coordinates. `gtk_window.size()` (`gtk_window_get_size`) is
    // the exact logical-pixel inverse of `gtk_window_resize()`.
    let gtk_size = window.gtk_window().ok().map(|gtk_window| gtk_window.size());
    let fallback = window.inner_size().ok().map(|size| (size.width, size.height));
    choose_logical_inner_size(gtk_size, fallback, scale_factor)
}

#[cfg(not(target_os = "linux"))]
fn window_logical_inner_size(window: &tauri::Window, scale_factor: f64) -> Option<(u32, u32)> {
    let fallback = window.inner_size().ok().map(|size| (size.width, size.height));
    choose_logical_inner_size(None, fallback, scale_factor)
}

fn window_snapshot(window: &tauri::Window) -> WindowSnapshot {
    // Position stays in device pixels (the only unambiguous way to name a
    // monitor on a mixed-DPI desktop, see `WindowState`); the client size is
    // recorded in logical pixels so the same apparent size survives a DPI
    // change.
    let scale_factor = sane_scale_factor(window.scale_factor().unwrap_or(1.0));
    WindowSnapshot {
        outer_position: window
            .outer_position()
            .ok()
            .map(|position| (position.x, position.y)),
        inner_size: window_logical_inner_size(window, scale_factor),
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
    if write_window_state_now(path, &state).is_err() {
        diag(DiagEvent::WindowStatePersistFailed);
    }
}

fn persist_window_state_on_close(tracker: &WindowStateTracker, window: &tauri::Window) {
    persist_window_state_snapshot(tracker, window_snapshot(window));
}

// ---------------------------------------------------------------------------
// DPI-aware geometry resolution
// ---------------------------------------------------------------------------
//
// Three facts shape a restore:
//
// * `window-state.json` records the outer position in device pixels (the only
//   unambiguous way to name a monitor on a mixed-DPI desktop) and the client
//   size in logical pixels (so the same apparent size survives a DPI change);
// * the window API applies device pixels and every monitor may run at a
//   different scale factor, so the size is converted with the scale of the
//   monitor that actually holds the window;
// * the API positions the *outer* frame but sizes the *client* area, so the
//   non-client frame (title bar + borders) has to be reserved inside the target
//   work area. Without that, a work-area-sized window hangs off-screen by
//   exactly the title bar height.
//
// A legacy file (no version tag, written by the previous release) holds device
// pixels in all four fields and keeps its recorded size.

fn sane_scale_factor(scale_factor: f64) -> f64 {
    if !scale_factor.is_finite() || scale_factor <= 0.0 {
        1.0
    } else {
        scale_factor.clamp(MIN_SCALE_FACTOR, MAX_SCALE_FACTOR)
    }
}

fn to_logical(value: i32, scale_factor: f64) -> i32 {
    (f64::from(value) / sane_scale_factor(scale_factor)).round() as i32
}

fn to_logical_size(value: u32, scale_factor: f64) -> u32 {
    ((f64::from(value) / sane_scale_factor(scale_factor)).round().max(1.0)) as u32
}

fn to_physical_size(value: u32, scale_factor: f64) -> u32 {
    ((f64::from(value) * sane_scale_factor(scale_factor)).round().max(1.0)) as u32
}

/// Scale a non-client delta; unlike the size helpers this keeps an exact `0`
/// (a platform without a measurable frame must reserve nothing).
fn to_physical_delta(value: u32, scale_factor: f64) -> u32 {
    (f64::from(value) * sane_scale_factor(scale_factor)).round() as u32
}

fn to_logical_delta(value: u32, scale_factor: f64) -> u32 {
    (f64::from(value) / sane_scale_factor(scale_factor)).round() as u32
}

/// The saved geometry in one monitor's local, logical coordinates: the origin is
/// the monitor's top-left corner.
///
/// Used for the usability decision only, and deliberately monitor-local: on a
/// mixed-DPI desktop the global logical range of a 150 % monitor overlaps its
/// 100 % neighbour, so no global logical position is ever constructed.
fn geometry_in_monitor_local_space(
    state: &WindowState,
    units: GeometryUnits,
    monitor: &MonitorGeometry,
) -> WindowState {
    let scale_factor = monitor.scale_factor;
    let bounds = monitor.bounds;
    let width = match units {
        GeometryUnits::Logical => state.width,
        GeometryUnits::Physical => to_logical_size(state.width, scale_factor),
    };
    let height = match units {
        GeometryUnits::Logical => state.height,
        GeometryUnits::Physical => to_logical_size(state.height, scale_factor),
    };
    WindowState {
        x: state
            .x
            .map(|x| to_logical(x.saturating_sub(bounds.x), scale_factor)),
        y: state
            .y
            .map(|y| to_logical(y.saturating_sub(bounds.y), scale_factor)),
        width,
        height,
        maximized: state.maximized,
    }
}

/// The saved geometry in the device pixels of one monitor: what gets applied.
fn geometry_in_monitor_devices(
    state: &WindowState,
    units: GeometryUnits,
    monitor: &MonitorGeometry,
) -> PhysicalGeometry {
    let (width, height) = match units {
        GeometryUnits::Logical => (
            to_physical_size(state.width, monitor.scale_factor),
            to_physical_size(state.height, monitor.scale_factor),
        ),
        GeometryUnits::Physical => (state.width, state.height),
    };
    PhysicalGeometry {
        x: state.x.unwrap_or(monitor.bounds.work_area_x),
        y: state.y.unwrap_or(monitor.bounds.work_area_y),
        width,
        height,
    }
}

/// Work area of a monitor in device pixels; platforms that report an empty work
/// area fall back to the monitor rect, and a fully degenerate monitor yields
/// `None` so nothing is guessed from it.
fn effective_work_area(monitor: &MonitorGeometry) -> Option<WorkArea> {
    let bounds = monitor.bounds;
    let area = if bounds.work_area_width > 0 && bounds.work_area_height > 0 {
        WorkArea {
            x: bounds.work_area_x,
            y: bounds.work_area_y,
            width: bounds.work_area_width,
            height: bounds.work_area_height,
        }
    } else if bounds.width > 0 && bounds.height > 0 {
        WorkArea {
            x: bounds.x,
            y: bounds.y,
            width: bounds.width,
            height: bounds.height,
        }
    } else {
        return None;
    };
    Some(area)
}

/// The monitor's usability rectangle in the same local, logical space as
/// [`geometry_in_monitor_local_space`].
fn monitor_decision_bounds(monitor: &MonitorGeometry) -> Option<MonitorBounds> {
    let area = effective_work_area(monitor)?;
    let bounds = monitor.bounds;
    let scale_factor = monitor.scale_factor;
    Some(MonitorBounds {
        x: 0,
        y: 0,
        width: to_logical_size(bounds.width, scale_factor),
        height: to_logical_size(bounds.height, scale_factor),
        work_area_x: to_logical(area.x.saturating_sub(bounds.x), scale_factor),
        work_area_y: to_logical(area.y.saturating_sub(bounds.y), scale_factor),
        work_area_width: to_logical_size(area.width, scale_factor),
        work_area_height: to_logical_size(area.height, scale_factor),
    })
}

/// True when `monitor` is the screen that still holds the saved title bar.
///
/// Two passes, because position and size deserve different judgement:
///
/// 1. strict — the size is usable as recorded on this monitor, judged by the
///    same contract as [`resolve_window_state`] (minimum size and reachable
///    title bar) in this monitor's logical pixels;
/// 2. lenient — the size is below the current minimum (a legacy device-pixel
///    record from a high-DPI screen, or an old small window) but the title bar
///    is still reachable here. Applying the logical minimum to device pixels
///    would wrongly relocate such a window to the primary monitor; the plan
///    clamps the size anyway, so the position is what matters.
fn monitor_hosts_saved(
    state: &WindowState,
    units: GeometryUnits,
    monitor: &MonitorGeometry,
) -> bool {
    let Some(bounds) = monitor_decision_bounds(monitor) else {
        return false;
    };
    let local = geometry_in_monitor_local_space(state, units, monitor);
    if resolve_window_state(Some(local), std::slice::from_ref(&bounds)).from_saved {
        return true;
    }
    titlebar_is_visible_on_monitor(&local, &bounds)
}

/// Non-client frame (title bar + borders) in logical pixels.
///
/// Measured from the window that was just created from the config, so the
/// work-area clamp can reserve it at the target DPI.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
struct WindowDecoration {
    width: u32,
    height: u32,
}

/// Measure the frame of an existing window in logical pixels.
///
/// `outer_size` is the frame, `inner_size` the client area. Platforms with
/// client-side decorations report the same rect, and a hidden window may not
/// report sizes at all; in both cases nothing is reserved instead of guessing.
fn measure_window_decoration(window: &tauri::Window) -> WindowDecoration {
    let scale_factor = sane_scale_factor(window.scale_factor().unwrap_or(1.0));
    let (Ok(outer), Ok(inner)) = (window.outer_size(), window.inner_size()) else {
        return WindowDecoration::default();
    };
    if outer.width <= inner.width || outer.height <= inner.height {
        return WindowDecoration::default();
    }
    WindowDecoration {
        width: to_logical_delta(outer.width - inner.width, scale_factor),
        height: to_logical_delta(outer.height - inner.height, scale_factor),
    }
}

/// Fit the client size into what the frame leaves of the work area, then place
/// the *outer* box inside that work area.
///
/// `keep_position` keeps the saved outer position (clamped); otherwise the
/// window is centred, which is what a relocated or first-start window wants.
fn place_in_work_area(
    requested: PhysicalGeometry,
    scale_factor: f64,
    decoration: WindowDecoration,
    area: &WorkArea,
    keep_position: bool,
) -> PhysicalGeometry {
    let frame_width = to_physical_delta(decoration.width, scale_factor);
    let frame_height = to_physical_delta(decoration.height, scale_factor);
    // The client area may only use what the frame leaves behind.
    let usable_width = area.width.saturating_sub(frame_width).max(1);
    let usable_height = area.height.saturating_sub(frame_height).max(1);
    let min_width = to_physical_size(MIN_WINDOW_WIDTH, scale_factor).min(usable_width);
    let min_height = to_physical_size(MIN_WINDOW_HEIGHT, scale_factor).min(usable_height);
    // `.max(min)` before `.min(usable)` keeps the minimum on screens that are
    // smaller than it: the window then fills the usable area instead of spilling
    // off the work area.
    let width = requested.width.max(min_width).min(usable_width);
    let height = requested.height.max(min_height).min(usable_height);

    let outer_width = i64::from(width) + i64::from(frame_width);
    let outer_height = i64::from(height) + i64::from(frame_height);
    let area_right = i64::from(area.x) + i64::from(area.width);
    let area_bottom = i64::from(area.y) + i64::from(area.height);
    let max_x = (area_right - outer_width).max(i64::from(area.x));
    let max_y = (area_bottom - outer_height).max(i64::from(area.y));
    let (x, y) = if keep_position {
        (
            i64::from(requested.x).clamp(i64::from(area.x), max_x),
            i64::from(requested.y).clamp(i64::from(area.y), max_y),
        )
    } else {
        (
            i64::from(area.x) + (i64::from(area.width) - outer_width).max(0) / 2,
            i64::from(area.y) + (i64::from(area.height) - outer_height).max(0) / 2,
        )
    };

    PhysicalGeometry {
        x: x as i32,
        y: y as i32,
        width,
        height,
    }
}

/// Decide the geometry to apply before the window is shown.
///
/// * usable saved position → restore it on the monitor that still holds the
///   title bar, size converted to that monitor's DPI and clamped into its work
///   area;
/// * saved data whose position is unusable (monitor unplugged, work area
///   shrank, DPI changed) → keep the saved size, clamp it and re-centre it on a
///   live monitor instead of throwing the size away;
/// * missing/corrupt state → the shipped size, clamped and centred, so a first
///   start on a small screen never asks for a window bigger than the desktop.
///
/// `physical: None` only happens when the platform reports no usable monitor at
/// all; the caller then keeps the config geometry and still shows the window.
fn plan_window_restore(
    saved: Option<SavedWindowGeometry>,
    monitors: &[MonitorGeometry],
    fallback_index: usize,
    decoration: WindowDecoration,
) -> RestorePlan {
    let saved = saved.filter(|saved| {
        plausible_saved_dimensions(saved.state.width, saved.state.height)
    });
    let maximized = saved.map(|saved| saved.state.maximized).unwrap_or(false);

    if monitors.is_empty() {
        return RestorePlan {
            physical: None,
            logical: None,
            maximized,
            outcome: RestoreOutcome::ShippedDefault,
        };
    }

    let fallback_index = fallback_index.min(monitors.len() - 1);
    let units = saved
        .map(|saved| saved.units)
        .unwrap_or(GeometryUnits::Logical);
    let state = saved.map(|saved| saved.state);

    // The physical position picks the monitor: every candidate is tested in its
    // own pixels, so a mixed-DPI desktop never maps two screens onto one
    // logical coordinate range.
    let matched_index = state.and_then(|state| {
        if state.x.is_none() || state.y.is_none() {
            return None;
        }
        monitors
            .iter()
            .position(|monitor| monitor_hosts_saved(&state, units, monitor))
    });
    let keeps_position = matched_index.is_some();
    let target_index = matched_index.unwrap_or(fallback_index);

    let monitor = monitors[target_index];
    let Some(area) = effective_work_area(&monitor) else {
        return RestorePlan {
            physical: None,
            logical: None,
            maximized,
            outcome: RestoreOutcome::ShippedDefault,
        };
    };

    let chosen = state.unwrap_or_else(|| WindowState::default_geometry(false));
    let requested = geometry_in_monitor_devices(&chosen, units, &monitor);
    let placed = place_in_work_area(
        requested,
        monitor.scale_factor,
        decoration,
        &area,
        keeps_position,
    );

    let outcome = if keeps_position {
        RestoreOutcome::Saved
    } else if state.is_some() {
        RestoreOutcome::Relocated
    } else {
        RestoreOutcome::ShippedDefault
    };

    RestorePlan {
        physical: Some(placed),
        logical: Some(WindowState {
            // Position stays in device pixels; the size is remembered logical
            // so the next DPI change re-scales only the size.
            x: Some(placed.x),
            y: Some(placed.y),
            width: to_logical_size(placed.width, monitor.scale_factor),
            height: to_logical_size(placed.height, monitor.scale_factor),
            maximized: false,
        }),
        maximized,
        outcome,
    }
}

/// Apply the persisted geometry while the window is still hidden. Best effort:
/// every failure is a diagnostic event, never an early return, and the caller
/// always shows the window afterwards.
fn restore_window_geometry(window: &tauri::Window, tracker: &WindowStateTracker) {
    let saved = tracker
        .path
        .as_deref()
        .and_then(load_saved_window_geometry);
    let monitors = monitor_geometries(window);
    let fallback_index = primary_monitor_index(window, &monitors);
    // Measured before the geometry is applied, so the frame of the config-sized
    // window describes this DPI's title bar.
    let decoration = measure_window_decoration(window);
    let plan = plan_window_restore(saved, &monitors, fallback_index, decoration);

    match plan.physical {
        Some(geometry) => {
            if window
                .set_size(tauri::PhysicalSize::new(geometry.width, geometry.height))
                .is_err()
            {
                diag(DiagEvent::WindowStateRestoreFailed {
                    step: diagnostics::WindowStateStep::Size,
                });
            }
            if window
                .set_position(tauri::PhysicalPosition::new(geometry.x, geometry.y))
                .is_err()
            {
                diag(DiagEvent::WindowStateRestoreFailed {
                    step: diagnostics::WindowStateStep::Position,
                });
            }
            tracker.set_last_normal(plan.logical);
        }
        None => tracker.set_last_normal(None),
    }

    if plan.maximized && window.maximize().is_err() {
        diag(DiagEvent::WindowStateRestoreFailed {
            step: diagnostics::WindowStateStep::Maximize,
        });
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

fn read_worker_stdout(pipe: ChildStdout, state: SharedBackendState, bridge: IpcBridge) {
    std::thread::spawn(move || pump_worker_stdout(BufReader::new(pipe), &state, &bridge));
}

/// The framing loop and what EOF does.
///
/// `bridge` is the generation whose pipe this is, and the outcome at EOF is
/// scoped to that generation: a replaced worker's stdout closes while its
/// successor is already serving requests, so failing the live bridge's requests
/// here would report the running worker as `BACKEND_EXITED` and drop its stdin.
fn pump_worker_stdout<R: BufRead>(reader: R, state: &SharedBackendState, bridge: &IpcBridge) {
    for line in reader.lines() {
        match line {
            Ok(line) => handle_worker_message(state, bridge, line.trim_end_matches('\r')),
            Err(err) => {
                push_log(
                    state,
                    format!("[backend:ipc] failed to read frame: {}", err),
                );
                break;
            }
        }
    }
    fail_all_pending(bridge, "BACKEND_EXITED", "backend worker exited");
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
    let timeout = effective_timeout(&request.method, &request.path, request.timeout_ms);
    // One budget for the whole call: the handshake and the round trip share it.
    let deadline = Instant::now() + timeout;
    // A frame written before the worker reported ready is answered by nobody, so
    // the handshake comes first.
    let ready_budget = deadline
        .saturating_duration_since(Instant::now())
        .min(IPC_READY_TIMEOUT);
    if let Err(err) = wait_for_ready(&bridge, ready_budget) {
        let code = if bridge.exited.load(Ordering::Acquire) {
            "BACKEND_EXITED"
        } else {
            "BACKEND_START_FAILED"
        };
        return Err(ipc_error(code, err));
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
    let frame = CallFrame {
        op: "call",
        id: &id,
        method: &request.method,
        path: &request.path,
        query: request.query.as_ref(),
        json: request.json.as_ref(),
        form: request.form.as_ref(),
        // The resolved budget goes over the wire as well: a worker that runs an
        // un-timed request keeps writing after this side gave up on it, and that
        // write is what a cancel cannot take back.
        timeout_ms: Some(u64::try_from(timeout.as_millis()).unwrap_or(u64::MAX)),
    };
    if let Err(err) = send_worker_frame(&bridge, &frame) {
        bridge.pending.lock().unwrap().remove(&id);
        return Err(err);
    }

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

    {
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
    }

    // One bridge per start: the pending map, the ready slot, the stdin handle and
    // the cancel tombstones all belong to exactly one worker generation. Nothing
    // a previous generation still owns can be inherited, cleared or released
    // here, and its own stdout EOF is scoped to its own bridge.
    let bridge = IpcBridge::default();
    bridge.exited.store(false, Ordering::Release);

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
            // Installed together with the child: a reader of `ipc` and a reader
            // of `child` always see the same generation.
            locked.ipc = bridge.clone();
            push_log_locked(&mut locked, "[backend] Worker spawned (IPC)");
        }
        if let Some(stdout) = stdout {
            read_worker_stdout(stdout, Arc::clone(state), bridge.clone());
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
            // A failed start leaves no worker behind: whether this generation's
            // bridge was installed or spawn failed and the previous one is still
            // in place, neither may report itself as running.
            ipc_bridge(state).exited.store(true, Ordering::Release);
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
    backend_status_internal(state.inner())
}

fn backend_status_internal(state: &SharedBackendState) -> Result<serde_json::Value, String> {
    // Reaping (and recording the exit code it finds) belongs to whoever owns the
    // lifecycle: a stop that is waiting for its child reaps it and then clears
    // the failure fields, so a poll that reaps in that window would answer
    // `error` for the stop the user asked for.
    //
    // `try_lock` rather than `lock`: the guard is held for a whole start (up to
    // `IPC_READY_TIMEOUT`) and a whole stop, and a status query must not queue
    // behind it — it just reports the snapshot it can see and leaves the child
    // alone while a transition owns it.
    let lifecycle = state
        .lock()
        .map_err(|err| err.to_string())?
        .lifecycle
        .clone();
    let reaping = match lifecycle.try_lock() {
        Ok(guard) => Some(guard),
        // A start or stop owns the child: reaping it is that transition's job.
        Err(TryLockError::WouldBlock) => None,
        // Poisoned by a transition that panicked: nobody owns it any more, and
        // the guard is still a lock.
        Err(TryLockError::Poisoned(err)) => Some(err.into_inner()),
    };
    if reaping.is_some() {
        sync_child_state(state);
    }
    drop(reaping);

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

    let healthy = has_child && check_backend_health_internal(state);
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
// Diagnostic log commands (read location / clear history)
// ---------------------------------------------------------------------------

/// Read-only view of the on-disk diagnostic log lifecycle.
#[derive(serde::Serialize)]
struct DiagnosticLogInfo {
    /// Tauri-resolved application log directory (never the executable dir).
    directory: String,
    file_name: String,
    max_file_bytes: u64,
    max_rotated_files: usize,
    max_total_bytes: u64,
    files: Vec<diagnostics::LogFile>,
    total_bytes: u64,
}

fn diagnostic_log_dir(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    app.path()
        .app_log_dir()
        .map_err(|_| "无法解析应用日志目录".to_string())
}

#[tauri::command]
fn get_diagnostic_log_info(app: tauri::AppHandle) -> Result<DiagnosticLogInfo, String> {
    let directory = diagnostic_log_dir(&app)?;
    let inventory = diagnostics::inventory(&directory);
    Ok(DiagnosticLogInfo {
        directory: directory.display().to_string(),
        file_name: diagnostics::LOG_FILE_NAME.to_string(),
        max_file_bytes: diagnostics::MAX_LOG_FILE_BYTES,
        max_rotated_files: diagnostics::MAX_ROTATED_FILES,
        max_total_bytes: diagnostics::MAX_TOTAL_LOG_BYTES,
        files: inventory.files,
        total_bytes: inventory.total_bytes,
    })
}

/// Remove this app's diagnostic log files; unrelated files are left alone.
#[tauri::command]
fn clear_diagnostic_logs(app: tauri::AppHandle) -> Result<u32, String> {
    let directory = diagnostic_log_dir(&app)?;
    diagnostics::clear(&directory)
        .map(|removed| removed as u32)
        .map_err(|_| "清除诊断日志失败".to_string())
}

/// Record that the renderer has the desktop workspace frame on screen (#428).
///
/// The event carries no payload — no timing, no path, no user data — and this
/// command never fails: the marker is diagnostic only, so the UI must not be
/// able to observe anything from it.
#[tauri::command]
fn record_frontend_workspace_visible() {
    diag(DiagEvent::FrontendWorkspaceVisible);
}

/// Record that the first screen's data batch has settled (#272).
///
/// `ok` says whether every first-screen read succeeded; `requests` says how many
/// reads were in the batch, which is the only thing that tells a failed read
/// (`ok=false requests=7`) apart from a shell that never got ready
/// (`ok=false requests=0`). Both are scalars, so nothing else can reach the file,
/// and the command never fails: the marker is diagnostic only.
#[tauri::command]
fn record_frontend_settled(ok: bool, requests: usize) {
    diag(DiagEvent::FrontendSettled { ok, requests });
}

// ---------------------------------------------------------------------------
// Generated HTML preview command (open the default browser)
// ---------------------------------------------------------------------------
//
// The renderer sends **only the HTML text**. There is no path, URL or file name
// parameter, so this command cannot be turned into a generic opener: the target
// is always a content-addressed file the shell itself just wrote into the app
// cache. Size bounds, the static allow-list and target re-validation live in
// `explainer_artifact` / `explainer_html`; the capability set stays untouched
// (see `docs/EXPLAINER_HTML_EXPORT.md`).

/// What the renderer learns after a successful open. No absolute path: the
/// page has no use for it, and not sending it keeps local paths out of the UI.
#[derive(serde::Serialize)]
struct GeneratedHtmlPreview {
    file_name: String,
    bytes: usize,
}

/// Structured, bounded failure for the renderer (stable code + safe message).
#[derive(serde::Serialize)]
struct GeneratedHtmlPreviewError {
    code: &'static str,
    message: String,
}

impl From<explainer_artifact::ArtifactError> for GeneratedHtmlPreviewError {
    fn from(error: explainer_artifact::ArtifactError) -> Self {
        Self {
            code: error.code(),
            message: error.message(),
        }
    }
}

impl GeneratedHtmlPreviewError {
    fn unavailable() -> Self {
        explainer_artifact::ArtifactError::Unavailable.into()
    }
}

fn explainer_preview_dir(app: &tauri::AppHandle) -> Result<PathBuf, GeneratedHtmlPreviewError> {
    app.path()
        .app_cache_dir()
        .map(|dir| dir.join(explainer_artifact::ARTIFACT_DIR_NAME))
        .map_err(|_| GeneratedHtmlPreviewError::unavailable())
}

/// Ask the OS to open one already-validated local file with its default handler.
///
/// This is the shell plugin's Rust-side `open` (the same `open` crate the plugin
/// ships): it takes a path, never a URL string built from renderer input, and
/// spawns detached so no browser process handle is retained.
#[allow(deprecated)]
fn open_in_default_browser(
    app: &tauri::AppHandle,
    path: &Path,
) -> Result<(), GeneratedHtmlPreviewError> {
    use tauri_plugin_shell::ShellExt;

    let target = path
        .to_str()
        .ok_or_else(GeneratedHtmlPreviewError::unavailable)?;
    app.shell()
        .open(target.to_string(), None)
        .map_err(|_| GeneratedHtmlPreviewError::unavailable())
}

/// Write the renderer's generated explainer HTML to the app cache and open it in
/// the system default browser.
#[tauri::command]
async fn open_generated_html_preview(
    app: tauri::AppHandle,
    html: String,
) -> Result<GeneratedHtmlPreview, GeneratedHtmlPreviewError> {
    let dir = explainer_preview_dir(&app)?;
    let written = explainer_artifact::write_preview(&dir, &html)?;
    explainer_artifact::ensure_open_target(&dir, &written.path)?;
    open_in_default_browser(&app, &written.path)?;
    Ok(GeneratedHtmlPreview {
        file_name: written.file_name,
        bytes: written.bytes,
    })
}

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    diag(DiagEvent::ProcessStart);

    diag(DiagEvent::StateInit);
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
        diag(DiagEvent::WindowsJobInit);
        let job = create_kill_on_close_job(&backend_state);
        if let Ok(mut locked) = backend_state.lock() {
            locked.job = RawHandle(job);
        }
    }

    // The worker and WebView can initialize independently after the Windows
    // Job Object is installed. The startup gate still checks worker health.
    let bg_state = backend_state.clone();
    let autostart = std::thread::spawn(move || {
        diag(DiagEvent::BackendAutostartBegin);
        match start_backend_internal(&bg_state) {
            Ok(msg) => {
                diag(DiagEvent::BackendAutostartFinished { ok: true });
                push_log(&bg_state, format!("[auto-start] {}", msg));
            }
            Err(err) => {
                diag(DiagEvent::BackendAutostartFinished { ok: false });
                push_log(&bg_state, format!("[auto-start] {}", err));
            }
        }
    });

    diag(DiagEvent::AppBuild);
    let state_for_setup = backend_state.clone();
    let state_for_events = backend_state.clone();
    let window_state_path = window_state_path();
    if let Some(path) = window_state_path.as_deref() {
        cleanup_stale_window_state_temp(path);
    }
    let window_tracker = Arc::new(WindowStateTracker::new(window_state_path));
    let tracker_for_setup = Arc::clone(&window_tracker);
    let tracker_for_events = Arc::clone(&window_tracker);

    let app_result = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_process::init())
        .manage(backend_state.clone())
        .setup(move |app| {
            // Bind the diagnostic sink to Tauri's application log directory as
            // early as possible; events before this point are flushed here.
            match app.path().app_log_dir() {
                Ok(dir) => diagnostics::init(dir),
                Err(_) => {
                    // Fail closed: without a platform log directory nothing is
                    // persisted and nothing is guessed.
                }
            }
            diag(DiagEvent::SetupEntered);

            // --- 1. Count the window labels from config ---
            diag(DiagEvent::SetupWindowCount {
                count: app.webview_windows().len(),
            });

            // --- 2. Get or create the main window ---
            let main_window = match app.get_webview_window("main") {
                Some(win) => {
                    diag(DiagEvent::SetupWindowReused);
                    win
                }
                None => {
                    let win = tauri::WebviewWindowBuilder::new(
                        app,
                        "main",
                        tauri::WebviewUrl::App("index.html".into()),
                    )
                    .title("知返")
                    .inner_size(
                        f64::from(DEFAULT_WINDOW_WIDTH),
                        f64::from(DEFAULT_WINDOW_HEIGHT),
                    )
                    .min_inner_size(
                        f64::from(MIN_WINDOW_WIDTH),
                        f64::from(MIN_WINDOW_HEIGHT),
                    )
                    .background_color(tauri::window::Color(
                        WINDOW_BACKGROUND_COLOR.0,
                        WINDOW_BACKGROUND_COLOR.1,
                        WINDOW_BACKGROUND_COLOR.2,
                        WINDOW_BACKGROUND_COLOR.3,
                    ))
                    .resizable(true)
                    // Same contract as the config-declared window
                    // (`visible: false`): hidden until the restored geometry is
                    // applied, so the default geometry is never painted.
                    .visible(false)
                    .build();
                    match win {
                        Ok(w) => {
                            diag(DiagEvent::SetupWindowCreated);
                            w
                        }
                        Err(e) => {
                            // Only the static event is persisted; the error text
                            // stays in the returned/stdout diagnostic path.
                            diag(DiagEvent::SetupWindowCreateFailed);
                            let msg = format!("setup: FATAL - window build failed: {}", e);
                            return Err(Box::new(std::io::Error::new(
                                std::io::ErrorKind::Other,
                                msg,
                            )));
                        }
                    }
                }
            };

            // --- 3. Restore remembered geometry, then show and focus ---
            // The window is hidden at this point (config `visible: false`, or
            // the fallback builder above), so the restored geometry is applied
            // before the first frame is painted instead of after it.
            //
            // The restore is best effort by construction, but a panic there must
            // not leave a running process with no visible window, so it is
            // guarded: `show()` below runs for the restored, relocated, default
            // and corrupt-file outcomes alike.
            let window_handle = main_window.as_ref().window();
            let restore = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                restore_window_geometry(&window_handle, &tracker_for_setup);
            }));
            if restore.is_err() {
                push_log(
                    &state_for_setup,
                    "[window] geometry restore panicked; falling back to config geometry",
                );
            }

            let show_result = main_window.show();
            diag(DiagEvent::SetupWindowShown {
                ok: show_result.is_ok(),
            });
            if show_result.is_err() {
                // Retry once: a window that silently stayed hidden would leave
                // the app running with no UI at all.
                let retry = main_window.show();
                diag(DiagEvent::SetupWindowShown { ok: retry.is_ok() });
            }

            let focus_result = main_window.set_focus();
            diag(DiagEvent::SetupWindowFocused {
                ok: focus_result.is_ok(),
            });

            diag(DiagEvent::SetupCompleted);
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
                    diag(DiagEvent::WindowCloseRequested);
                    persist_window_state_on_close(&tracker_for_events, window);
                    WindowLifecycleEvent::CloseRequested
                }
                tauri::WindowEvent::Destroyed => {
                    diag(DiagEvent::WindowDestroyed);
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
                    // `app.exit_requested` is not recorded here: the run-loop
                    // callback records it once the event loop actually accepts
                    // the request (see `exit_chain_event`).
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
            get_diagnostic_log_info,
            clear_diagnostic_logs,
            record_frontend_workspace_visible,
            record_frontend_settled,
            open_generated_html_preview,
            ipc_send,
            ipc_cancel
        ])
        .build(tauri::generate_context!());

    let app = match app_result {
        Ok(app) => app,
        Err(error) => {
            // Setup can fail before the background thread acquires the lifecycle
            // lock. Reap that launch before exiting so it cannot leave a worker.
            let _ = autostart.join();
            cleanup_backend(&backend_state, "desktop setup failed");
            panic!("error while running tauri application: {error}");
        }
    };

    // Nothing after `run` is reachable (it never returns), so the exit chain is
    // recorded here, inside the callback: `app.exit_requested` when the event
    // loop accepts the request, `process.exit` when the loop is being destroyed
    // (the process exits immediately afterwards).
    let exit_requested = AtomicBool::new(false);
    app.run(move |_app_handle, event| {
        if let Some(chain_event) = exit_chain_event(&event) {
            if let Some(diag_event) = exit_chain_record(chain_event, &exit_requested) {
                diag(diag_event);
            }
        }
    });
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
    mod explainer_html_guard;
    mod generated_html_preview;
    mod ipc_generation;
    mod log_lifecycle;
    mod real_template_fixture;
}

// ---------------------------------------------------------------------------
// DPI-aware window geometry regression tests
// ---------------------------------------------------------------------------
//
// They live in `lib.rs` because this package may only touch `src/lib.rs` and
// `tauri.conf.json`; everything here is pure (no window handle, no monitor).

#[cfg(test)]
mod window_geometry {
    use super::*;

    fn monitor(x: i32, y: i32, width: u32, height: u32, scale_factor: f64) -> MonitorGeometry {
        monitor_with_work_area(x, y, width, height, x, y, width, height, scale_factor)
    }

    #[allow(clippy::too_many_arguments)]
    fn monitor_with_work_area(
        x: i32,
        y: i32,
        width: u32,
        height: u32,
        work_x: i32,
        work_y: i32,
        work_width: u32,
        work_height: u32,
        scale_factor: f64,
    ) -> MonitorGeometry {
        MonitorGeometry {
            bounds: MonitorBounds {
                x,
                y,
                width,
                height,
                work_area_x: work_x,
                work_area_y: work_y,
                work_area_width: work_width,
                work_area_height: work_height,
            },
            scale_factor,
        }
    }

    /// A current-format record: device-pixel position, logical client size.
    fn saved(
        x: Option<i32>,
        y: Option<i32>,
        width: u32,
        height: u32,
        maximized: bool,
    ) -> SavedWindowGeometry {
        SavedWindowGeometry {
            state: WindowState {
                x,
                y,
                width,
                height,
                maximized,
            },
            units: GeometryUnits::Logical,
        }
    }

    /// A file written before `WINDOW_STATE_VERSION`: device pixels everywhere.
    fn legacy(
        x: Option<i32>,
        y: Option<i32>,
        width: u32,
        height: u32,
        maximized: bool,
    ) -> SavedWindowGeometry {
        SavedWindowGeometry {
            units: GeometryUnits::Physical,
            ..saved(x, y, width, height, maximized)
        }
    }

    fn plan_for(saved: Option<SavedWindowGeometry>, monitors: &[MonitorGeometry]) -> RestorePlan {
        plan_window_restore(saved, monitors, 0, WindowDecoration::default())
    }

    fn plan_with_frame(
        saved: Option<SavedWindowGeometry>,
        monitors: &[MonitorGeometry],
        decoration: WindowDecoration,
    ) -> RestorePlan {
        plan_window_restore(saved, monitors, 0, decoration)
    }

    fn geometry(plan: &RestorePlan) -> PhysicalGeometry {
        plan.physical.expect("a usable monitor must yield geometry")
    }

    fn work_area_of(monitor: &MonitorGeometry) -> WorkArea {
        effective_work_area(monitor).expect("monitor must have a work area")
    }

    fn assert_inside(geometry: PhysicalGeometry, area: &WorkArea) {
        let right = i64::from(geometry.x) + i64::from(geometry.width);
        let bottom = i64::from(geometry.y) + i64::from(geometry.height);
        assert!(
            geometry.x >= area.x
                && geometry.y >= area.y
                && geometry.width > 0
                && geometry.height > 0
                && right <= i64::from(area.x) + i64::from(area.width)
                && bottom <= i64::from(area.y) + i64::from(area.height),
            "geometry {geometry:?} must fit inside work area {area:?}"
        );
    }

    fn test_state_path(name: &str) -> PathBuf {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("target")
            .join("window-state-tests")
            .join("dpi");
        std::fs::create_dir_all(&dir).unwrap();
        dir.join(format!("{}-{}.json", name, std::process::id()))
    }

    #[test]
    fn logical_size_follows_the_current_scale_factor() {
        // Same DPI: the record comes back as recorded.
        let plan = plan_for(
            Some(saved(Some(100), Some(50), 1000, 700, false)),
            &[monitor(0, 0, 1920, 1080, 1.0)],
        );
        assert_eq!(plan.outcome, RestoreOutcome::Saved);
        assert_eq!(
            geometry(&plan),
            PhysicalGeometry { x: 100, y: 50, width: 1000, height: 700 }
        );
        assert!(!plan.maximized);
        assert_eq!(
            plan.logical,
            Some(WindowState {
                x: Some(100),
                y: Some(50),
                width: 1000,
                height: 700,
                maximized: false,
            })
        );

        // Recorded at 100 %, now 200 %: same apparent size, twice the pixels.
        let plan = plan_for(
            Some(saved(Some(100), Some(50), 1000, 700, false)),
            &[monitor(0, 0, 3840, 2160, 2.0)],
        );
        assert_eq!(
            geometry(&plan),
            PhysicalGeometry { x: 100, y: 50, width: 2000, height: 1400 }
        );
        assert_eq!(
            plan.logical.map(|state| (state.width, state.height)),
            Some((1000, 700)),
            "the logical size must round-trip"
        );
    }

    #[test]
    fn mixed_dpi_desktop_picks_the_monitor_from_the_physical_position() {
        // Left screen 100 %, right screen 150 %. Their *logical* ranges overlap,
        // so only the physical position identifies the target screen.
        let monitors = [
            monitor(-1920, 0, 1920, 1080, 1.0),
            monitor(0, 0, 3800, 2160, 1.5),
        ];

        // On the right screen: 1000x700 logical becomes 1500x1050 device pixels.
        let plan = plan_for(
            Some(saved(Some(2000), Some(100), 1000, 700, false)),
            &monitors,
        );
        assert_eq!(plan.outcome, RestoreOutcome::Saved);
        let placed = geometry(&plan);
        assert!(placed.x >= 0, "must stay on the right-hand monitor");
        assert_eq!((placed.width, placed.height), (1500, 1050));
        assert_inside(placed, &work_area_of(&monitors[1]));

        // On the left screen the size is not rescaled.
        let plan = plan_for(
            Some(saved(Some(-1200), Some(100), 1000, 700, false)),
            &monitors,
        );
        assert_eq!(plan.outcome, RestoreOutcome::Saved);
        assert_eq!(
            geometry(&plan),
            PhysicalGeometry { x: -1200, y: 100, width: 1000, height: 700 }
        );
    }

    #[test]
    fn legacy_file_keeps_its_pixel_size() {
        // No version tag: every field is device pixels, so a 150 % monitor must
        // not scale the recorded size again.
        let plan = plan_for(
            Some(legacy(Some(200), Some(100), 1200, 900, false)),
            &[monitor(0, 0, 2560, 1440, 1.5)],
        );
        assert_eq!(plan.outcome, RestoreOutcome::Saved);
        assert_eq!(
            geometry(&plan),
            PhysicalGeometry { x: 200, y: 100, width: 1200, height: 900 }
        );
    }

    #[test]
    fn geometry_is_clamped_into_the_work_area_and_the_minimum_size() {
        // Oversized, and its title bar sat under a 32px top taskbar.
        let with_taskbar = monitor_with_work_area(0, 0, 1920, 1080, 0, 32, 1920, 1048, 1.0);
        let plan = plan_for(Some(saved(Some(0), Some(0), 4000, 3000, false)), &[with_taskbar]);
        assert_eq!(plan.outcome, RestoreOutcome::Relocated);
        assert_eq!(
            geometry(&plan),
            PhysicalGeometry { x: 0, y: 32, width: 1920, height: 1048 }
        );
        assert_inside(geometry(&plan), &work_area_of(&with_taskbar));

        // Below the shipped minimum: the position is still the right one, so
        // it is kept and only the size is clamped up.
        let plan = plan_for(
            Some(saved(Some(10), Some(10), 200, 100, false)),
            &[monitor(0, 0, 1920, 1080, 1.0)],
        );
        assert_eq!(plan.outcome, RestoreOutcome::Saved);
        assert_eq!(
            geometry(&plan),
            PhysicalGeometry {
                x: 10,
                y: 10,
                width: MIN_WINDOW_WIDTH,
                height: MIN_WINDOW_HEIGHT,
            }
        );

        // A screen smaller than the minimum: the window fills the work area.
        let tiny = monitor(0, 0, 640, 480, 1.0);
        let plan = plan_for(Some(saved(Some(0), Some(0), 1200, 800, false)), &[tiny]);
        let placed = geometry(&plan);
        assert_eq!((placed.width, placed.height), (640, 480));
        assert_inside(placed, &work_area_of(&tiny));

        // The minimum is logical too: 760x560 at 150 % is 1140x840 pixels.
        let plan = plan_for(
            Some(saved(Some(0), Some(0), 1, 1, false)),
            &[monitor(0, 0, 1920, 1080, 1.5)],
        );
        assert_eq!((geometry(&plan).width, geometry(&plan).height), (1140, 840));

        // Platforms that report an empty work area fall back to the monitor
        // rect instead of declaring every saved position unusable.
        let no_work_area = MonitorGeometry {
            bounds: MonitorBounds {
                x: 0,
                y: 0,
                width: 1920,
                height: 1080,
                work_area_x: 0,
                work_area_y: 0,
                work_area_width: 0,
                work_area_height: 0,
            },
            scale_factor: 1.0,
        };
        let plan = plan_for(Some(saved(Some(100), Some(50), 1000, 700, false)), &[no_work_area]);
        assert_eq!(plan.outcome, RestoreOutcome::Saved);
        assert_eq!(
            geometry(&plan),
            PhysicalGeometry { x: 100, y: 50, width: 1000, height: 700 }
        );
    }

    #[test]
    fn unplugged_monitor_relocates_and_bad_dimensions_fall_back() {
        // Recorded on a second monitor to the right that is now gone: the size
        // survives, the position is re-centred on the live screen.
        let single = [monitor(0, 0, 1920, 1080, 1.0)];
        let plan = plan_for(Some(saved(Some(2400), Some(100), 1200, 800, false)), &single);
        assert_eq!(plan.outcome, RestoreOutcome::Relocated);
        assert_eq!(
            geometry(&plan),
            PhysicalGeometry {
                x: (1920 - 1200) / 2,
                y: (1080 - 800) / 2,
                width: 1200,
                height: 800,
            }
        );
        assert_inside(geometry(&plan), &work_area_of(&single[0]));

        // The relocation targets the requested fallback (primary) monitor.
        let monitors = [
            monitor(-1920, 0, 1920, 1080, 1.0),
            monitor(0, 0, 1920, 1080, 1.0),
        ];
        let plan = plan_window_restore(
            Some(saved(Some(9000), Some(9000), 1000, 700, false)),
            &monitors,
            1,
            WindowDecoration::default(),
        );
        assert_eq!(plan.outcome, RestoreOutcome::Relocated);
        assert_inside(geometry(&plan), &work_area_of(&monitors[1]));

        // Missing or implausible sizes are treated like a missing file.
        for (width, height) in [(0, 0), (0, 700), (1000, 0)] {
            let plan = plan_for(Some(saved(Some(100), Some(50), width, height, false)), &single);
            assert_eq!(plan.outcome, RestoreOutcome::ShippedDefault);
            assert_eq!(geometry(&plan).width, DEFAULT_WINDOW_WIDTH);
        }

        // No usable monitor at all: keep the config geometry, keep the flag.
        let plan = plan_for(Some(saved(Some(100), Some(50), 1000, 700, true)), &[]);
        assert_eq!(plan.physical, None);
        assert_eq!(plan.logical, None);
        assert!(plan.maximized);
    }

    #[test]
    fn non_client_frame_is_reserved_inside_the_work_area() {
        // 10x40 logical title bar/borders: the client area may only take the
        // work area minus the frame, otherwise the frame hangs off-screen by
        // exactly the title bar height.
        let frame = WindowDecoration {
            width: 10,
            height: 40,
        };
        let monitors = [monitor(0, 0, 1920, 1080, 1.0)];
        let plan = plan_with_frame(
            Some(saved(Some(0), Some(0), 5000, 3000, false)),
            &monitors,
            frame,
        );
        let placed = geometry(&plan);
        assert_eq!((placed.width, placed.height), (1910, 1040));
        assert_eq!((placed.x, placed.y), (0, 0));
        assert!(
            placed.x + placed.width as i32 + frame.width as i32 <= 1920
                && placed.y + placed.height as i32 + frame.height as i32 <= 1080
        );

        // The frame is logical too: at 150 % it reserves 15x60 device pixels.
        let monitors = [monitor(0, 0, 3840, 2160, 1.5)];
        let plan = plan_with_frame(
            Some(saved(Some(0), Some(0), 5000, 3000, false)),
            &monitors,
            frame,
        );
        let placed = geometry(&plan);
        assert_eq!((placed.width, placed.height), (3840 - 15, 2160 - 60));

        // Centring accounts for the frame as well.
        let monitors = [monitor(0, 0, 1920, 1080, 1.0)];
        let plan = plan_with_frame(None, &monitors, frame);
        let placed = geometry(&plan);
        let outer_width = i64::from(placed.width) + i64::from(frame.width);
        let outer_height = i64::from(placed.height) + i64::from(frame.height);
        assert_eq!(placed.x, ((1920 - outer_width) / 2) as i32);
        assert_eq!(placed.y, ((1080 - outer_height) / 2) as i32);
    }

    #[test]
    fn device_pixel_records_are_not_judged_by_the_logical_minimum() {
        // A legacy file from a 150 % screen: 1000x700 *device* pixels is a
        // 667x467 logical window, i.e. below today's 760x560 logical minimum.
        // Applying that logical floor to device pixels would reject the
        // position and relocate a window that is still on its own screen.
        let monitors = [
            monitor(0, 0, 1920, 1080, 1.0),
            monitor(1920, 0, 2880, 1620, 1.5),
        ];
        let plan = plan_for(
            Some(legacy(Some(2100), Some(100), 1000, 700, false)),
            &monitors,
        );
        assert_eq!(plan.outcome, RestoreOutcome::Saved);
        let placed = geometry(&plan);
        assert!(placed.x >= 1920, "must stay on the secondary screen");
        // The position is kept; only the size is clamped up to that screen's
        // 760x560 *logical* minimum (1140x840 device pixels at 150 %).
        assert_eq!((placed.width, placed.height), (1140, 840));
        assert_inside(placed, &work_area_of(&monitors[1]));
    }

    #[test]
    fn missing_state_centres_the_shipped_size_inside_the_work_area() {
        // First start on 1366x768 with a 24px top taskbar: the shipped 1200x800
        // is taller than the work area and must be clamped.
        let monitors = [monitor_with_work_area(
            0, 0, 1366, 768, 0, 24, 1366, 744, 1.0,
        )];
        let plan = plan_for(None, &monitors);
        assert_eq!(plan.outcome, RestoreOutcome::ShippedDefault);
        assert_eq!(
            geometry(&plan),
            PhysicalGeometry {
                x: (1366 - 1200) / 2,
                y: 24,
                width: 1200,
                height: 744,
            }
        );
    }

    #[test]
    fn maximized_flag_survives_every_outcome() {
        let monitors = [monitor(0, 0, 1920, 1080, 1.0)];

        // Still on screen.
        let plan = plan_for(Some(saved(Some(100), Some(50), 1000, 700, true)), &monitors);
        assert_eq!(plan.outcome, RestoreOutcome::Saved);
        assert!(plan.maximized);
        assert_eq!(plan.logical.map(|state| state.maximized), Some(false));

        // Its monitor is gone.
        let plan = plan_for(
            Some(saved(Some(9000), Some(9000), 1000, 700, true)),
            &monitors,
        );
        assert_eq!(plan.outcome, RestoreOutcome::Relocated);
        assert!(plan.maximized);

        // Saved before the window was ever resized: no normal position yet.
        let plan = plan_for(Some(saved(None, None, 1000, 700, true)), &monitors);
        assert_eq!(plan.outcome, RestoreOutcome::Relocated);
        assert!(plan.maximized);
        assert_eq!(
            geometry(&plan),
            PhysicalGeometry {
                x: (1920 - 1000) / 2,
                y: (1080 - 700) / 2,
                width: 1000,
                height: 700,
            }
        );
    }

    #[test]
    fn scale_factor_and_size_conversions_are_sanitized() {
        for broken in [0.0, -1.0, f64::NAN, f64::INFINITY, f64::NEG_INFINITY] {
            assert_eq!(sane_scale_factor(broken), 1.0, "input {broken}");
        }
        assert_eq!(sane_scale_factor(0.01), MIN_SCALE_FACTOR);
        assert_eq!(sane_scale_factor(100.0), MAX_SCALE_FACTOR);

        for scale_factor in [1.0, 1.25, 1.5, 2.0, 3.0] {
            for size in [MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT, 1000, 1200, 1600] {
                let physical = to_physical_size(size, scale_factor);
                assert!(physical >= 1);
                assert_eq!(
                    to_logical_size(physical, scale_factor),
                    size,
                    "{size} logical at {scale_factor}"
                );
            }
        }
    }

    #[test]
    fn plan_never_leaves_every_work_area() {
        let monitors = [
            monitor_with_work_area(-1920, 0, 1920, 1080, -1920, 0, 1920, 1040, 1.0),
            monitor_with_work_area(0, 0, 2560, 1440, 0, 0, 2560, 1400, 1.5),
        ];
        let clips = [
            None,
            Some(saved(Some(0), Some(0), 100, 100, false)),
            Some(saved(Some(5000), Some(5000), 4000, 3000, false)),
            Some(saved(Some(-1900), Some(20), 1200, 800, false)),
            Some(saved(Some(-1900), Some(20), 1200, 800, true)),
            Some(saved(None, None, 1200, 800, false)),
            Some(legacy(Some(100), Some(100), 400, 300, false)),
            Some(legacy(Some(-1920), Some(0), 9000, 9000, false)),
        ];

        let frame = WindowDecoration {
            width: 10,
            height: 40,
        };
        for saved_state in clips {
            for fallback_index in 0..monitors.len() {
                let plan =
                    plan_window_restore(saved_state, &monitors, fallback_index, frame);
                let placed = geometry(&plan);
                // The *outer* box (client size plus frame) must stay inside.
                let fits_some_monitor = monitors.iter().any(|monitor| {
                    let area = work_area_of(monitor);
                    let frame_width = to_physical_delta(frame.width, monitor.scale_factor);
                    let frame_height = to_physical_delta(frame.height, monitor.scale_factor);
                    placed.x >= area.x
                        && placed.y >= area.y
                        && i64::from(placed.x) + i64::from(placed.width) + i64::from(frame_width)
                            <= i64::from(area.x) + i64::from(area.width)
                        && i64::from(placed.y) + i64::from(placed.height) + i64::from(frame_height)
                            <= i64::from(area.y) + i64::from(area.height)
                });
                assert!(
                    fits_some_monitor,
                    "plan {plan:?} for {saved_state:?} left every work area"
                );
                assert!(plan.logical.is_some());
            }
        }
    }

    #[test]
    fn state_file_versions_are_read_back_correctly() {
        // Current format: tagged and read back as logical (position physical).
        let path = test_state_path("current-format");
        let state = WindowState {
            x: Some(-120),
            y: Some(48),
            width: 1280,
            height: 720,
            maximized: false,
        };
        write_window_state_now(&path, &state).unwrap();
        let raw = std::fs::read_to_string(&path).unwrap();
        let json: serde_json::Value = serde_json::from_str(&raw).unwrap();
        assert_eq!(
            json.get("version").and_then(serde_json::Value::as_u64),
            Some(u64::from(WINDOW_STATE_VERSION))
        );
        let loaded = load_saved_window_geometry(&path).unwrap();
        assert_eq!(loaded.units, GeometryUnits::Logical);
        assert_eq!(loaded.state, state);
        let _ = std::fs::remove_file(&path);

        // Previous release: no tag, device pixels everywhere.
        let path = test_state_path("legacy-format");
        std::fs::write(
            &path,
            r#"{"x":2000,"y":100,"width":1500,"height":1050,"maximized":true}"#,
        )
        .unwrap();
        let loaded = load_saved_window_geometry(&path).unwrap();
        assert_eq!(loaded.units, GeometryUnits::Physical);
        assert_eq!(
            loaded.state,
            WindowState {
                x: Some(2000),
                y: Some(100),
                width: 1500,
                height: 1050,
                maximized: true,
            }
        );

        // Corrupt or absent: no saved geometry, never a panic.
        std::fs::write(&path, "{ not json").unwrap();
        assert_eq!(load_saved_window_geometry(&path), None);
        let _ = std::fs::remove_file(&path);
        assert_eq!(load_saved_window_geometry(&path), None);
    }

    #[test]
    fn shipped_window_config_matches_the_restore_contract() {
        let raw = include_str!("../tauri.conf.json");
        let config: serde_json::Value = serde_json::from_str(raw).unwrap();
        let window = &config["app"]["windows"][0];

        assert_eq!(window["label"].as_str(), Some("main"));
        assert_eq!(
            window["width"].as_f64(),
            Some(f64::from(DEFAULT_WINDOW_WIDTH))
        );
        assert_eq!(
            window["height"].as_f64(),
            Some(f64::from(DEFAULT_WINDOW_HEIGHT))
        );
        assert_eq!(
            window["minWidth"].as_f64(),
            Some(f64::from(MIN_WINDOW_WIDTH)),
            "the OS minimum must match the restore minimum"
        );
        assert_eq!(
            window["minHeight"].as_f64(),
            Some(f64::from(MIN_WINDOW_HEIGHT))
        );
        assert_eq!(
            window["visible"].as_bool(),
            Some(false),
            "the main window must start hidden so the restored geometry is never painted"
        );
        assert_eq!(window["resizable"].as_bool(), Some(true));
        assert_eq!(window["fullscreen"].as_bool(), Some(false));

        let background: tauri::window::Color = window["backgroundColor"]
            .as_str()
            .expect("the window background color must be set")
            .parse()
            .expect("the window background color must be a hex color");
        assert_eq!(
            (background.0, background.1, background.2, background.3),
            WINDOW_BACKGROUND_COLOR,
            "the frame color must match the frontend --app-bg surface"
        );
    }
}
