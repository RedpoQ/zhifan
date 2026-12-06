//! Bounded, fail-closed desktop diagnostic log.
//!
//! ## Why this module exists
//!
//! The desktop shell used to append free-form text to `desktop-startup.log`
//! next to the executable, with no size limit, rotation, retention or privacy
//! contract. This module replaces that with an explicit lifecycle:
//!
//! * the target directory is Tauri's `app_log_dir()` (an application log
//!   directory resolved by the platform, initialized from `setup`), never the
//!   executable directory;
//! * the active file is bounded by [`MAX_LOG_FILE_BYTES`] and rotated into at
//!   most [`MAX_ROTATED_FILES`] archives, so on-disk history is capped at
//!   `MAX_LOG_FILE_BYTES * (1 + MAX_ROTATED_FILES)`;
//! * persistence is **fail-closed by construction**: the only thing that can
//!   reach disk is a [`DiagEvent`] — a static event code plus, at most, a
//!   `usize` count, a `bool` flag or a static step label. There is no
//!   `Custom(String)` escape hatch, so an error object, a path, a URL, an
//!   Authorization header or a provider credential can never be serialized
//!   into the file even if a caller wants to.
//! * human-readable detail (error text, spawn command, CWD, backend
//!   stdout/stderr) stays in the in-memory ring owned by `lib.rs` and is never
//!   written here.
//!
//! ## Persisted levels (production policy)
//!
//! [`DiagLevel`] only has `Info`, `Warn` and `Error`. `Debug`/`Trace` cannot be
//! represented, so no verbose payload can be persisted by accident. Release
//! builds therefore persist exactly the static `Info`/`Warn`/`Error` event
//! codes; everything below `Info` is unreachable rather than merely filtered.
//!
//! ## Concurrency
//!
//! Files are opened per append (no long-lived handle), so the settings UI can
//! clear the history while the app runs — including on Windows, where deleting
//! an open file would otherwise fail. Every mutation (append, rotation, prune,
//! clear) is serialized by one process-wide lock.

use std::collections::VecDeque;
use std::fs;
use std::io::Write as IoWrite;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::Serialize;

/// Active file name inside the application log directory.
pub(crate) const LOG_FILE_NAME: &str = "zhifan-desktop.log";
/// Raw backend output dump written by `lib.rs` when a backend start fails.
///
/// Deliberately **not** a managed name of this module: it carries the worker's
/// own stdout/stderr verbatim, which the allow-list here can never hold. It is
/// still removed by [`clear`] so the settings button keeps meaning "delete what
/// this app wrote into its log directory".
pub(crate) const BACKEND_DUMP_FILE_NAME: &str = "zhifan-backend-failure.log";
/// Size cap for the active file; rotation starts before exceeding it.
pub(crate) const MAX_LOG_FILE_BYTES: u64 = 512 * 1024;
/// Number of rotated archives kept next to the active file (`.1` ..= `.3`).
pub(crate) const MAX_ROTATED_FILES: usize = 3;
/// Total on-disk budget: active file plus every retained archive.
pub(crate) const MAX_TOTAL_LOG_BYTES: u64 = MAX_LOG_FILE_BYTES * (1 + MAX_ROTATED_FILES as u64);
/// Lines buffered until the app log directory is known (before `setup`).
pub(crate) const MAX_PENDING_LINES: usize = 64;
/// Hard cap for a single rendered line; nothing longer is persisted.
pub(crate) const MAX_LOG_LINE_BYTES: usize = 512;

// ---------------------------------------------------------------------------
// Levels and static events
// ---------------------------------------------------------------------------

/// Persisted severity. Deliberately closed: no `Debug`/`Trace` variant exists,
/// so a debug payload can never be written to disk.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub(crate) enum DiagLevel {
    Info,
    Warn,
    Error,
}

impl DiagLevel {
    pub(crate) fn label(self) -> &'static str {
        match self {
            DiagLevel::Info => "INFO",
            DiagLevel::Warn => "WARN",
            DiagLevel::Error => "ERROR",
        }
    }
}

/// Static step labels for window-geometry restoration failures.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum WindowStateStep {
    Position,
    Size,
    Maximize,
}

impl WindowStateStep {
    fn label(self) -> &'static str {
        match self {
            WindowStateStep::Position => "position",
            WindowStateStep::Size => "size",
            WindowStateStep::Maximize => "maximize",
        }
    }
}

/// The complete allow-list of persistable diagnostics.
///
/// Every variant is a fixed code. The only data a variant may carry are
/// `usize` counts, `bool` flags and static enum labels, so a line rendered from
/// this type cannot contain a secret, a filesystem path, a filename, a URL or a
/// raw error message.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum DiagEvent {
    ProcessStart,
    StateInit,
    WindowsJobInit,
    AppBuild,
    SetupEntered,
    SetupWindowCount { count: usize },
    SetupWindowReused,
    SetupWindowCreated,
    SetupWindowCreateFailed,
    SetupWindowShown { ok: bool },
    SetupWindowFocused { ok: bool },
    SetupCompleted,
    BackendAutostartBegin,
    BackendAutostartFinished { ok: bool },
    WindowCloseRequested,
    WindowDestroyed,
    AppExitRequested,
    WindowStateMonitorsFailed,
    WindowStatePersistFailed,
    WindowStateRestoreFailed { step: WindowStateStep },
    FrontendWorkspaceVisible,
    FrontendSettled { ok: bool, requests: usize },
    ProcessExit,
}

/// Every event, used by the deterministic checks in `src/tests/diagnostics.rs`.
#[cfg(test)]
pub(crate) const ALL_EVENTS: &[DiagEvent] = &[
    DiagEvent::ProcessStart,
    DiagEvent::StateInit,
    DiagEvent::WindowsJobInit,
    DiagEvent::AppBuild,
    DiagEvent::SetupEntered,
    DiagEvent::SetupWindowCount { count: 0 },
    DiagEvent::SetupWindowCount {
        count: usize::MAX,
    },
    DiagEvent::SetupWindowReused,
    DiagEvent::SetupWindowCreated,
    DiagEvent::SetupWindowCreateFailed,
    DiagEvent::SetupWindowShown { ok: true },
    DiagEvent::SetupWindowShown { ok: false },
    DiagEvent::SetupWindowFocused { ok: true },
    DiagEvent::SetupWindowFocused { ok: false },
    DiagEvent::SetupCompleted,
    DiagEvent::BackendAutostartBegin,
    DiagEvent::BackendAutostartFinished { ok: true },
    DiagEvent::BackendAutostartFinished { ok: false },
    DiagEvent::WindowCloseRequested,
    DiagEvent::WindowDestroyed,
    DiagEvent::AppExitRequested,
    DiagEvent::WindowStateMonitorsFailed,
    DiagEvent::WindowStatePersistFailed,
    DiagEvent::WindowStateRestoreFailed {
        step: WindowStateStep::Position,
    },
    DiagEvent::WindowStateRestoreFailed {
        step: WindowStateStep::Size,
    },
    DiagEvent::WindowStateRestoreFailed {
        step: WindowStateStep::Maximize,
    },
    DiagEvent::FrontendWorkspaceVisible,
    // `frontend.settled` carries both a result flag and a count, so both
    // outcomes (and the worst-case count) are pinned by the render checks.
    DiagEvent::FrontendSettled {
        ok: true,
        requests: 0,
    },
    DiagEvent::FrontendSettled {
        ok: false,
        requests: usize::MAX,
    },
    DiagEvent::ProcessExit,
];

impl DiagEvent {
    /// Stable diagnostic code. Never derived from runtime data.
    pub(crate) fn code(self) -> &'static str {
        match self {
            DiagEvent::ProcessStart => "process.start",
            DiagEvent::StateInit => "init.state",
            DiagEvent::WindowsJobInit => "init.windows_job",
            DiagEvent::AppBuild => "init.app_build",
            DiagEvent::SetupEntered => "setup.entered",
            DiagEvent::SetupWindowCount { .. } => "setup.window_count",
            DiagEvent::SetupWindowReused => "setup.window.reused",
            DiagEvent::SetupWindowCreated => "setup.window.created",
            DiagEvent::SetupWindowCreateFailed => "setup.window.create_failed",
            DiagEvent::SetupWindowShown { .. } => "setup.window.shown",
            DiagEvent::SetupWindowFocused { .. } => "setup.window.focused",
            DiagEvent::SetupCompleted => "setup.completed",
            DiagEvent::BackendAutostartBegin => "backend.autostart.begin",
            DiagEvent::BackendAutostartFinished { .. } => "backend.autostart.finished",
            DiagEvent::WindowCloseRequested => "window.close_requested",
            DiagEvent::WindowDestroyed => "window.destroyed",
            DiagEvent::AppExitRequested => "app.exit_requested",
            DiagEvent::WindowStateMonitorsFailed => "window_state.monitors_failed",
            DiagEvent::WindowStatePersistFailed => "window_state.persist_failed",
            DiagEvent::WindowStateRestoreFailed { .. } => "window_state.restore_failed",
            DiagEvent::FrontendWorkspaceVisible => "frontend.workspace_visible",
            DiagEvent::FrontendSettled { .. } => "frontend.settled",
            DiagEvent::ProcessExit => "process.exit",
        }
    }

    pub(crate) fn level(self) -> DiagLevel {
        match self {
            DiagEvent::SetupWindowCreateFailed => DiagLevel::Error,
            DiagEvent::WindowStateMonitorsFailed
            | DiagEvent::WindowStatePersistFailed
            | DiagEvent::WindowStateRestoreFailed { .. } => DiagLevel::Warn,
            DiagEvent::SetupWindowShown { ok } => flagged_level(ok),
            DiagEvent::SetupWindowFocused { ok } => flagged_level(ok),
            DiagEvent::BackendAutostartFinished { ok } => flagged_level(ok),
            DiagEvent::FrontendSettled { ok, .. } => flagged_level(ok),
            _ => DiagLevel::Info,
        }
    }

    /// The only dynamic values a persisted line may contain: digits and
    /// `true`/`false`, plus static enum labels.
    fn safe_field(self) -> Option<String> {
        match self {
            DiagEvent::SetupWindowCount { count } => Some(format!("count={}", count)),
            DiagEvent::SetupWindowShown { ok }
            | DiagEvent::SetupWindowFocused { ok }
            | DiagEvent::BackendAutostartFinished { ok } => {
                Some(format!("ok={}", ok))
            }
            DiagEvent::WindowStateRestoreFailed { step } => {
                Some(format!("step={}", step.label()))
            }
            // The first-screen read count is what tells a real `ok=false` (a read
            // failed) apart from `ok=false requests=0` (the shell never got ready).
            DiagEvent::FrontendSettled { ok, requests } => {
                Some(format!("ok={} requests={}", ok, requests))
            }
            _ => None,
        }
    }
}

fn flagged_level(ok: bool) -> DiagLevel {
    if ok {
        DiagLevel::Info
    } else {
        DiagLevel::Warn
    }
}

/// Production persistence policy.
///
/// The default is `Info` and above, i.e. every static lifecycle event. It is a
/// policy on *levels* only: the event allow-list and the absence of dynamic
/// payloads are what keep secrets out, not this filter. Raising `min_level`
/// keeps only warnings/errors on disk, and it can never accept a level the
/// [`DiagLevel`] enum does not define.
#[derive(Clone, Copy, Debug)]
pub(crate) struct LogEventPolicy {
    pub(crate) min_level: DiagLevel,
}

impl Default for LogEventPolicy {
    fn default() -> Self {
        Self {
            min_level: DiagLevel::Info,
        }
    }
}

impl LogEventPolicy {
    pub(crate) fn accepts(self, event: DiagEvent) -> bool {
        event.level() >= self.min_level
    }
}

/// Render one persisted line: `<UTC timestamp> <LEVEL> <static code> [safe field]`.
pub(crate) fn render_line(event: DiagEvent, timestamp: &str) -> String {
    let mut line = String::with_capacity(96);
    line.push_str(timestamp);
    line.push(' ');
    line.push_str(event.level().label());
    line.push(' ');
    line.push_str(event.code());
    if let Some(field) = event.safe_field() {
        line.push(' ');
        line.push_str(&field);
    }
    line.push('\n');
    line
}

// ---------------------------------------------------------------------------
// Timestamps (no dependency: UTC civil date from the Unix epoch)
// ---------------------------------------------------------------------------

fn utc_now_timestamp() -> String {
    let elapsed = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default();
    utc_timestamp(elapsed.as_secs(), elapsed.subsec_millis())
}

pub(crate) fn utc_timestamp(secs: u64, millis: u32) -> String {
    let days = (secs / 86_400) as i64;
    let rest = secs % 86_400;
    let (year, month, day) = civil_from_days(days);
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}.{:03}Z",
        year,
        month,
        day,
        rest / 3600,
        (rest % 3600) / 60,
        rest % 60,
        millis
    )
}

/// Howard Hinnant's `civil_from_days`: days since 1970-01-01 -> (y, m, d).
fn civil_from_days(days_since_epoch: i64) -> (i64, u32, u32) {
    let z = days_since_epoch + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let day_of_era = (z - era * 146_097) as u64; // [0, 146096]
    let year_of_era =
        (day_of_era - day_of_era / 1_460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let year = year_of_era as i64 + era * 400;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let month_position = (5 * day_of_year + 2) / 153; // [0, 11]
    let day = (day_of_year - (153 * month_position + 2) / 5 + 1) as u32;
    let month = if month_position < 10 {
        month_position + 3
    } else {
        month_position - 9
    } as u32;
    (if month <= 2 { year + 1 } else { year }, month, day)
}

// ---------------------------------------------------------------------------
// Bounded file lifecycle
// ---------------------------------------------------------------------------

/// A single persisted file, surfaced read-only to the settings UI.
#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub(crate) struct LogFile {
    pub(crate) name: String,
    pub(crate) bytes: u64,
}

/// What the settings UI shows about the on-disk diagnostic history.
#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
pub(crate) struct LogInventory {
    pub(crate) files: Vec<LogFile>,
    pub(crate) total_bytes: u64,
}

pub(crate) fn active_path(dir: &Path) -> PathBuf {
    dir.join(LOG_FILE_NAME)
}

pub(crate) fn rotated_path(dir: &Path, index: usize) -> PathBuf {
    dir.join(format!("{}.{}", LOG_FILE_NAME, index))
}

/// Append one rendered line, rotating first when the active file would exceed
/// the size cap.
///
/// The bound is enforced, not best-effort: if the active file is already at or
/// above the cap and rotation cannot be completed, the line is dropped and an
/// error is returned instead of appending to an over-sized file. Filesystem
/// errors never escape as panics — diagnostics must not take the app down.
pub(crate) fn append(dir: &Path, line: &str) -> std::io::Result<()> {
    let _guard = file_lock();

    // A rendered event is tiny by construction; anything larger is a bug (or a
    // future free-text escape hatch) and must not be persisted.
    if line.len() > MAX_LOG_LINE_BYTES {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "diagnostic line exceeds the single-line cap",
        ));
    }

    fs::create_dir_all(dir)?;
    let active = active_path(dir);
    let size = fs::metadata(&active).map(|meta| meta.len()).unwrap_or(0);

    // Rotate when this line would overflow, and also when an over-sized file was
    // left behind (for example by an older build): never append past the cap.
    let needs_rotation = size.saturating_add(line.len() as u64) > MAX_LOG_FILE_BYTES;
    let oversized = size > MAX_LOG_FILE_BYTES;
    if needs_rotation || oversized {
        rotate(dir)?;
        // If rotation could not remove the over-sized file, refuse to grow it.
        let remaining = fs::metadata(&active).map(|meta| meta.len()).unwrap_or(0);
        if remaining.saturating_add(line.len() as u64) > MAX_LOG_FILE_BYTES {
            return Err(std::io::Error::new(
                std::io::ErrorKind::Other,
                "active diagnostic file is still over the cap after rotation",
            ));
        }
    }

    let mut file = fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&active)?;
    file.write_all(line.as_bytes())
}

fn rotate(dir: &Path) -> std::io::Result<()> {
    if MAX_ROTATED_FILES == 0 {
        return ignore_missing(fs::remove_file(active_path(dir)));
    }
    // Drop the oldest archive, shift the rest down, promote the active file.
    // Any real failure aborts rotation so the caller can skip the write.
    ignore_missing(fs::remove_file(rotated_path(dir, MAX_ROTATED_FILES)))?;
    for index in (1..MAX_ROTATED_FILES).rev() {
        let from = rotated_path(dir, index);
        if from.exists() {
            ignore_missing(fs::rename(&from, rotated_path(dir, index + 1)))?;
        }
    }
    ignore_missing(fs::rename(active_path(dir), rotated_path(dir, 1)))
}

/// A missing source is not an error for rotation steps; anything else is.
fn ignore_missing(result: std::io::Result<()>) -> std::io::Result<()> {
    match result {
        Err(err) if err.kind() == std::io::ErrorKind::NotFound => Ok(()),
        other => other,
    }
}

/// Serializes every mutation of the diagnostic files (append, rotation, prune,
/// clear), so a concurrent clear cannot interleave with a size check + append.
fn file_lock() -> std::sync::MutexGuard<'static, ()> {
    static FILE_LOCK: Mutex<()> = Mutex::new(());
    FILE_LOCK
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Owned file names this module is allowed to delete. Anything else in the log
/// directory is left untouched.
fn is_managed_name(name: &str) -> bool {
    if name == LOG_FILE_NAME {
        return true;
    }
    name.strip_prefix(LOG_FILE_NAME)
        .and_then(|suffix| suffix.strip_prefix('.'))
        .map(|index| !index.is_empty() && index.bytes().all(|byte| byte.is_ascii_digit()))
        .unwrap_or(false)
}

fn managed_files(dir: &Path) -> Vec<(usize, PathBuf)> {
    let Ok(entries) = fs::read_dir(dir) else {
        return Vec::new();
    };
    let mut files: Vec<(usize, PathBuf)> = entries
        .flatten()
        .filter_map(|entry| {
            let name = entry.file_name().to_string_lossy().to_string();
            if !is_managed_name(&name) {
                return None;
            }
            let index = if name == LOG_FILE_NAME {
                0
            } else {
                name.rsplit('.').next()?.parse::<usize>().ok()?
            };
            Some((index, entry.path()))
        })
        .collect();
    files.sort_by_key(|(index, _)| *index);
    files
}

/// Enforce the retention policy: archives above [`MAX_ROTATED_FILES`] are
/// removed. Called once when the log directory is resolved so a shrunken
/// policy still converges.
pub(crate) fn prune_retention(dir: &Path) {
    let _guard = file_lock();
    for (index, path) in managed_files(dir) {
        if index > MAX_ROTATED_FILES {
            let _ = fs::remove_file(path);
        }
    }
}

/// Bounded, read-only view of the persisted history.
pub(crate) fn inventory(dir: &Path) -> LogInventory {
    let files: Vec<LogFile> = managed_files(dir)
        .into_iter()
        .filter(|(index, _)| *index <= MAX_ROTATED_FILES)
        .filter_map(|(_, path)| {
            let meta = fs::metadata(&path).ok()?;
            if !meta.is_file() {
                return None;
            }
            Some(LogFile {
                name: path.file_name()?.to_string_lossy().to_string(),
                bytes: meta.len(),
            })
        })
        .collect();
    let total_bytes = files.iter().map(|file| file.bytes).sum();
    LogInventory { files, total_bytes }
}

/// Remove every managed diagnostic file. Returns how many files were removed.
pub(crate) fn clear(dir: &Path) -> std::io::Result<usize> {
    let _guard = file_lock();
    let mut removed = 0;
    for (_, path) in managed_files(dir) {
        if fs::remove_file(path).is_ok() {
            removed += 1;
        }
    }
    if fs::remove_file(dir.join(BACKEND_DUMP_FILE_NAME)).is_ok() {
        removed += 1;
    }
    Ok(removed)
}

// ---------------------------------------------------------------------------
// Global sink
// ---------------------------------------------------------------------------

/// Rendered lines held until `setup` resolves the app log directory.
///
/// Before `setup` runs there is no app handle, so nothing is written and no
/// directory is guessed: lines wait in memory behind a small bounded buffer and
/// are flushed (or dropped) once the real directory is known.
#[derive(Default)]
pub(crate) struct PendingBuffer {
    lines: VecDeque<String>,
}

impl PendingBuffer {
    pub(crate) fn push(&mut self, line: String) {
        if self.lines.len() >= MAX_PENDING_LINES {
            self.lines.pop_front();
        }
        self.lines.push_back(line);
    }

    pub(crate) fn drain(&mut self) -> Vec<String> {
        self.lines.drain(..).collect()
    }
}

static LOG_DIR: OnceLock<PathBuf> = OnceLock::new();
static PENDING: Mutex<PendingBuffer> = Mutex::new(PendingBuffer {
    lines: VecDeque::new(),
});

fn pending() -> std::sync::MutexGuard<'static, PendingBuffer> {
    PENDING
        .lock()
        .unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Bind the sink to Tauri's `app_log_dir()` and flush what happened before.
pub(crate) fn init(dir: PathBuf) {
    if LOG_DIR.set(dir.clone()).is_err() {
        return;
    }
    prune_retention(&dir);
    let staged = pending().drain();
    for line in staged {
        let _ = append(&dir, &line);
    }
}

/// The resolved application log directory, once `init` has run.
pub(crate) fn log_dir() -> Option<&'static Path> {
    LOG_DIR.get().map(PathBuf::as_path)
}

/// Persist one static event. Safe to call from any thread; never panics and
/// never blocks on I/O after the directory is known.
pub(crate) fn log(event: DiagEvent) {
    if !LogEventPolicy::default().accepts(event) {
        return;
    }
    let line = render_line(event, &utc_now_timestamp());
    let dir = {
        // Check the directory while holding the queue lock so an event cannot
        // join the queue after setup has already drained it.
        let mut queued = pending();
        match log_dir() {
            Some(dir) => dir,
            None => {
                queued.push(line);
                return;
            }
        }
    };
    // Bounded and fail-closed: a rejected write is dropped, never queued
    // for retry, so an unwritable directory cannot grow memory either.
    let _ = append(dir, &line);
}
