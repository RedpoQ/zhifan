//! Deterministic checks for the bounded desktop diagnostic log lifecycle.
//!
//! These tests never touch the real application log directory: every case gets
//! its own throwaway directory under the OS temp dir.

use super::*;
use std::sync::atomic::{AtomicU64, Ordering};

use diagnostics::{DiagEvent, DiagLevel, LogEventPolicy, PendingBuffer, WindowStateStep};

static TEMP_SEQ: AtomicU64 = AtomicU64::new(0);

struct TempDir(PathBuf);

impl TempDir {
    fn new(label: &str) -> Self {
        let unique = TEMP_SEQ.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().join(format!(
            "zhifan-diag-{}-{}-{}",
            std::process::id(),
            unique,
            label
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).expect("temp log dir");
        Self(dir)
    }

    fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn dir_bytes(dir: &Path) -> Vec<(String, u64)> {
    let mut entries: Vec<(String, u64)> = std::fs::read_dir(dir)
        .expect("read log dir")
        .flatten()
        .filter_map(|entry| {
            let name = entry.file_name().to_string_lossy().to_string();
            let meta = entry.metadata().ok()?;
            meta.is_file().then_some((name, meta.len()))
        })
        .collect();
    entries.sort();
    entries
}

#[test]
fn rendered_lines_are_static_codes_plus_safe_scalars() {
    // The only values a persisted line may carry are digits, `true`/`false` and
    // static enum labels. Anything else (paths, URLs, headers, error text)
    // would show up here as an unexpected character.
    let timestamp = diagnostics::utc_timestamp(1_700_000_000, 0);
    assert_eq!(timestamp.len(), 24, "timestamp width must stay fixed");

    let mut payloads = Vec::new();
    let mut codes = Vec::new();
    for event in diagnostics::ALL_EVENTS {
        let line = diagnostics::render_line(*event, &timestamp);
        assert!(line.ends_with('\n'));
        assert_eq!(
            line.matches('\n').count(),
            1,
            "event line must be exactly one line: {line:?}"
        );
        let payload = line[timestamp.len() + 1..].trim_end_matches('\n');
        assert!(
            payload
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | ' ' | '=')),
            "unexpected character in persisted payload: {payload:?}"
        );
        assert!(
            payload.len() <= 64,
            "persisted payload must stay short: {payload:?}"
        );
        payloads.push(payload.to_string());
        codes.push(event.code());
    }

    // Events may share a code only when they are told apart by a safe field
    // (`ok=`, `step=`); no two events may render identically.
    let mut unique_payloads = payloads.clone();
    unique_payloads.sort();
    unique_payloads.dedup();
    assert_eq!(
        unique_payloads.len(),
        payloads.len(),
        "every event must render a distinguishable line"
    );

    for code in codes {
        assert!(
            code.chars()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || matches!(c, '.' | '_')),
            "event code must be a stable lowercase identifier: {code:?}"
        );
    }
}

#[test]
fn safe_fields_are_counts_flags_and_static_steps() {
    let timestamp = "2026-01-02T03:04:05.678Z";
    let counted = diagnostics::render_line(DiagEvent::SetupWindowCount { count: 3 }, timestamp);
    assert!(counted.contains(" count=3"));

    let flagged = diagnostics::render_line(DiagEvent::SetupWindowShown { ok: false }, timestamp);
    assert!(flagged.contains(" ok=false"));

    let stepped = diagnostics::render_line(
        DiagEvent::WindowStateRestoreFailed {
            step: WindowStateStep::Maximize,
        },
        timestamp,
    );
    assert!(stepped.contains(" step=maximize"));
}

/// #272: the first-screen settled marker carries exactly two safe scalars — a
/// result flag and a read count — so a failed read (`ok=false requests=7`) stays
/// distinguishable from a shell that never got ready (`ok=false requests=0`).
#[test]
fn frontend_settled_carries_only_the_result_flag_and_read_count() {
    let timestamp = "2026-01-02T03:04:05.678Z";

    let succeeded = diagnostics::render_line(
        DiagEvent::FrontendSettled {
            ok: true,
            requests: 3,
        },
        timestamp,
    );
    assert_eq!(
        succeeded,
        "2026-01-02T03:04:05.678Z INFO frontend.settled ok=true requests=3\n"
    );

    let failed_read = diagnostics::render_line(
        DiagEvent::FrontendSettled {
            ok: false,
            requests: 3,
        },
        timestamp,
    );
    assert_eq!(
        failed_read,
        "2026-01-02T03:04:05.678Z WARN frontend.settled ok=false requests=3\n"
    );

    // `requests=0` is a shell that never reported ready, not a failed read: the
    // two lines must not be interchangeable.
    let never_ready = diagnostics::render_line(
        DiagEvent::FrontendSettled {
            ok: false,
            requests: 0,
        },
        timestamp,
    );
    assert_eq!(
        never_ready,
        "2026-01-02T03:04:05.678Z WARN frontend.settled ok=false requests=0\n"
    );
    assert_ne!(never_ready, failed_read);
}

#[test]
fn utc_timestamp_is_fixed_width_and_correct() {
    assert_eq!(
        diagnostics::utc_timestamp(0, 0),
        "1970-01-01T00:00:00.000Z"
    );
    assert_eq!(
        diagnostics::utc_timestamp(1_700_000_000, 123),
        "2023-11-14T22:13:20.123Z"
    );
    // Leap day, to pin the civil-date conversion.
    assert_eq!(
        diagnostics::utc_timestamp(1_709_164_800, 0),
        "2024-02-29T00:00:00.000Z"
    );
}

#[test]
fn levels_are_closed_to_info_warn_error() {
    // No Debug/Trace variant exists, so a verbose payload cannot be persisted.
    assert_eq!(
        [DiagLevel::Info, DiagLevel::Warn, DiagLevel::Error].map(DiagLevel::label),
        ["INFO", "WARN", "ERROR"]
    );
    assert!(DiagLevel::Warn > DiagLevel::Info);
    assert!(DiagLevel::Error > DiagLevel::Warn);

    // Failures are never persisted as INFO.
    assert_eq!(DiagEvent::SetupWindowCreateFailed.level(), DiagLevel::Error);
    assert_eq!(
        DiagEvent::WindowStatePersistFailed.level(),
        DiagLevel::Warn
    );
    assert_eq!(
        DiagEvent::SetupWindowShown { ok: false }.level(),
        DiagLevel::Warn
    );
    assert_eq!(
        DiagEvent::BackendAutostartFinished { ok: true }.level(),
        DiagLevel::Info
    );
    assert!(LogEventPolicy::default().accepts(DiagEvent::ProcessStart));
}

#[test]
fn rotation_bounds_every_file_and_the_total_history() {
    let temp = TempDir::new("rotation");
    let dir = temp.path();
    let line = format!("{}\n", "x".repeat(400));

    // Push well past the total budget (active file + 3 archives).
    let writes = (diagnostics::MAX_LOG_FILE_BYTES * 8 / line.len() as u64) + 4;
    for _ in 0..writes {
        diagnostics::append(dir, &line).expect("append");
    }

    let files = dir_bytes(dir);
    assert!(
        files.len() <= 1 + diagnostics::MAX_ROTATED_FILES,
        "retention must cap the number of files: {files:?}"
    );
    assert!(
        files.iter().any(|(name, _)| name == diagnostics::LOG_FILE_NAME),
        "the active file must always exist: {files:?}"
    );
    for (name, bytes) in &files {
        assert!(
            *bytes <= diagnostics::MAX_LOG_FILE_BYTES,
            "{name} exceeded the per-file cap: {bytes}"
        );
    }
    let total: u64 = files.iter().map(|(_, bytes)| *bytes).sum();
    assert!(
        total <= diagnostics::MAX_TOTAL_LOG_BYTES,
        "total on-disk history exceeded the budget: {total}"
    );
    assert_eq!(
        files.len(),
        1 + diagnostics::MAX_ROTATED_FILES,
        "a full history should retain the active file and every archive: {files:?}"
    );

    // The oldest archive is the one dropped: `.4` must never appear.
    assert!(
        !files
            .iter()
            .any(|(name, _)| name == &format!("{}.4", diagnostics::LOG_FILE_NAME)),
        "rotation must not create archives past the retention limit: {files:?}"
    );
}

#[test]
fn retention_prune_removes_history_past_the_policy() {
    let temp = TempDir::new("prune");
    let dir = temp.path();
    let stale = dir.join(format!("{}.7", diagnostics::LOG_FILE_NAME));
    std::fs::write(&stale, b"stale").expect("write stale archive");
    let unrelated = dir.join("notes.txt");
    std::fs::write(&unrelated, b"keep me").expect("write unrelated file");
    diagnostics::append(dir, "2026-01-02T03:04:05.678Z INFO process.start\n")
        .expect("append");

    diagnostics::prune_retention(dir);

    assert!(!stale.exists(), "archives past retention must be pruned");
    assert!(unrelated.exists(), "unrelated files must be left alone");
    assert_eq!(diagnostics::inventory(dir).files.len(), 1);
}

#[test]
fn inventory_reports_only_managed_files() {
    let temp = TempDir::new("inventory");
    let dir = temp.path();
    diagnostics::append(dir, "2026-01-02T03:04:05.678Z INFO process.start\n")
        .expect("append");
    std::fs::write(dir.join(format!("{}.1", diagnostics::LOG_FILE_NAME)), b"abc")
        .expect("write rotated archive");
    std::fs::write(dir.join("notes.txt"), b"not a log").expect("write unrelated file");

    let inventory = diagnostics::inventory(dir);
    let mut names: Vec<String> = inventory.files.iter().map(|file| file.name.clone()).collect();
    names.sort();
    assert_eq!(
        names,
        vec![
            diagnostics::LOG_FILE_NAME.to_string(),
            format!("{}.1", diagnostics::LOG_FILE_NAME)
        ]
    );
    let active_line = "2026-01-02T03:04:05.678Z INFO process.start\n";
    assert_eq!(inventory.total_bytes, active_line.len() as u64 + 3);
}

#[test]
fn clear_removes_managed_files_and_keeps_the_rest() {
    let temp = TempDir::new("clear");
    let dir = temp.path();
    diagnostics::append(dir, "2026-01-02T03:04:05.678Z INFO process.start\n")
        .expect("append");
    for index in 1..=2 {
        std::fs::write(
            dir.join(format!("{}.{}", diagnostics::LOG_FILE_NAME, index)),
            b"abc",
        )
        .expect("write rotated archive");
    }
    let unrelated = dir.join("notes.txt");
    std::fs::write(&unrelated, b"keep me").expect("write unrelated file");

    let removed = diagnostics::clear(dir).expect("clear logs");

    assert_eq!(removed, 3);
    assert!(unrelated.exists());
    assert!(diagnostics::inventory(dir).files.is_empty());
}

#[test]
fn pending_buffer_is_bounded_and_keeps_the_newest_lines() {
    let mut pending = PendingBuffer::default();
    let total = diagnostics::MAX_PENDING_LINES + 10;
    for index in 0..total {
        pending.push(format!("line-{index}"));
    }
    let drained = pending.drain();
    assert_eq!(drained.len(), diagnostics::MAX_PENDING_LINES);
    assert_eq!(
        drained.first(),
        Some(&format!("line-{}", total - diagnostics::MAX_PENDING_LINES))
    );
    assert_eq!(drained.last(), Some(&format!("line-{}", total - 1)));
    assert!(pending.drain().is_empty());
}

#[test]
fn unavailable_log_directory_never_panics() {
    let temp = TempDir::new("unavailable");
    // A regular file where a directory is expected: every write must be a
    // rejected no-op instead of taking the app down.
    let blocked = temp.path().join("blocked");
    std::fs::write(&blocked, b"not a directory").expect("write blocking file");

    let result = diagnostics::append(&blocked, "2026-01-02T03:04:05.678Z INFO process.start\n");
    assert!(result.is_err(), "an unusable log directory must reject writes");

    assert_eq!(diagnostics::inventory(&blocked).files.len(), 0);
    assert_eq!(
        diagnostics::clear(&blocked).expect("clear on unavailable dir"),
        0
    );
}

#[test]
fn append_rejects_lines_over_the_single_line_cap() {
    let temp = TempDir::new("line-cap");
    let too_long = format!("{}\n", "y".repeat(diagnostics::MAX_LOG_LINE_BYTES));

    let err = diagnostics::append(temp.path(), &too_long).expect_err("line cap must reject");

    assert_eq!(err.kind(), std::io::ErrorKind::InvalidInput);
    assert!(diagnostics::inventory(temp.path()).files.is_empty());
}

#[test]
fn oversized_existing_file_is_rotated_instead_of_grown() {
    let temp = TempDir::new("oversized");
    let dir = temp.path();
    // Simulate a file left behind by a previous unbounded implementation.
    let legacy = vec![b'z'; (diagnostics::MAX_LOG_FILE_BYTES * 2) as usize];
    std::fs::write(diagnostics::active_path(dir), &legacy).expect("write legacy file");

    let line = "2026-01-02T03:04:05.678Z INFO process.start\n";
    diagnostics::append(dir, line).expect("append over a legacy file");

    assert_eq!(
        std::fs::metadata(diagnostics::active_path(dir))
            .expect("active metadata")
            .len(),
        line.len() as u64
    );
    assert_eq!(
        std::fs::metadata(diagnostics::rotated_path(dir, 1))
            .expect("archive metadata")
            .len(),
        legacy.len() as u64
    );
}

#[test]
fn failed_rotation_never_appends_past_the_cap() {
    let temp = TempDir::new("rotation-failure");
    let dir = temp.path();
    let line = "2026-01-02T03:04:05.678Z INFO process.start\n";

    // Fill the active file so the next line provably needs a rotation.
    let filler_len = (diagnostics::MAX_LOG_FILE_BYTES - line.len() as u64) + 1;
    let filler = vec![b'a'; filler_len as usize];    std::fs::write(diagnostics::active_path(dir), &filler).expect("write filler");

    // Simulate an un-removable oldest archive: `remove_file` on a directory
    // fails on every supported platform, so rotation must abort.
    std::fs::create_dir_all(diagnostics::rotated_path(dir, diagnostics::MAX_ROTATED_FILES))
        .expect("create blocking archive dir");

    let result = diagnostics::append(dir, line);
    assert!(
        result.is_err(),
        "append must fail when the rotation step cannot complete"
    );
    assert_eq!(
        std::fs::metadata(diagnostics::active_path(dir))
            .expect("active metadata")
            .len(),
        filler.len() as u64,
        "a failed rotation must not grow the active file"
    );
    assert!(
        std::fs::metadata(diagnostics::active_path(dir))
            .expect("active metadata")
            .len()
            <= diagnostics::MAX_LOG_FILE_BYTES
    );
}

#[test]
fn clear_removes_the_backend_failure_dump_too() {
    // The dump is not a managed name (it carries raw backend output), but the
    // settings button promises to delete what this app wrote into its log dir.
    let temp = TempDir::new("clear-dump");
    let dir = temp.path();
    let dump = dir.join(diagnostics::BACKEND_DUMP_FILE_NAME);
    std::fs::write(&dump, b"traceback").expect("write dump");

    let removed = diagnostics::clear(dir).expect("clear logs");

    assert_eq!(removed, 1);
    assert!(!dump.exists());
}

#[test]
fn a_successful_start_removes_the_previous_failure_dump() {
    // Failure once: the shell writes the worker's raw output to the dump.
    let temp = TempDir::new("dump-cleared-on-success");
    let dir = temp.path();
    let dump = dir.join(diagnostics::BACKEND_DUMP_FILE_NAME);
    let text = render_backend_dump(
        "BACKEND_START_FAILED: Backend failed to start: EOF",
        &["[backend:stderr] RuntimeError: ...".to_string()],
    );
    std::fs::write(&dump, text).expect("write dump");
    assert!(dump.exists(), "the failed start must leave a dump behind");

    // Success once: no stale traceback stays next to the current log.
    remove_backend_dump(dir);
    assert!(!dump.exists());

    // A success without a previous failure is a no-op, not an error.
    remove_backend_dump(dir);
    assert!(!dump.exists());
}
