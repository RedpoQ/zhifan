use super::*;
use std::io::Read;
use std::sync::atomic::Ordering;

#[test]
fn encode_frame_is_one_newline_terminated_json_line() {
    let json = serde_json::json!({"text": "a\nb"});
    let frame = CallFrame {
        op: "call",
        id: "id-1",
        method: "POST",
        path: "/api/documents/upload",
        query: None,
        json: Some(&json),
        form: None,
        timeout_ms: Some(180000),
    };
    let bytes = encode_frame(&frame).unwrap();
    assert!(bytes.ends_with(b"\n"));
    assert_eq!(bytes.iter().filter(|byte| **byte == b'\n').count(), 1);
    let text = String::from_utf8(bytes).unwrap();
    assert!(!text.trim_end_matches('\n').contains('\n'));
    assert!(text.contains("\"timeoutMs\":180000"));
}

#[test]
fn worker_result_and_error_frames_are_parsed() {
    match parse_worker_line(
        r#"{"op":"result","id":"a","status":200,"contentType":"application/json","body":"{\"ok\":true}"}"#,
    )
    .unwrap()
    {
        WorkerMessage::Result { id, response } => {
            assert_eq!(id, "a");
            assert_eq!(response.status, 200);
            assert_eq!(response.content_type, "application/json");
            assert_eq!(response.body, r#"{"ok":true}"#);
            assert_eq!(response.encoding, None);
        }
        other => panic!("unexpected frame: {:?}", other),
    }

    match parse_worker_line(
        r#"{"op":"error","id":"b","error":{"code":"IPC_INVALID_PATH","message":"bad"}}"#,
    )
    .unwrap()
    {
        WorkerMessage::Error { id, error } => {
            assert_eq!(id, "b");
            assert_eq!(error.code, "IPC_INVALID_PATH");
            assert_eq!(error.message, "bad");
        }
        other => panic!("unexpected frame: {:?}", other),
    }
}

#[test]
fn worker_ready_and_malformed_frames() {
    match parse_worker_line(r#"{"op":"ready","protocol":1,"pid":42}"#).unwrap() {
        WorkerMessage::Ready { protocol, pid } => {
            assert_eq!(protocol, 1);
            assert_eq!(pid, Some(42));
        }
        other => panic!("unexpected frame: {:?}", other),
    }
    assert!(parse_worker_line("not-json").is_err());
    assert!(parse_worker_line(r#"{"op":"unknown","id":"a"}"#).is_err());
    assert!(parse_worker_line(r#"{"op":"result","id":"a"}"#).is_err());
}

#[test]
fn pending_routing_is_by_id_and_first_completion_wins() {
    let bridge = IpcBridge::default();
    let first = register_pending(&bridge, "first");
    let second = register_pending(&bridge, "second");

    assert!(complete_pending(&bridge, "first", ok_response(200)));
    match first.slot.lock().unwrap().clone() {
        Some(IpcCompletion::Result(response)) => assert_eq!(response.status, 200),
        _ => panic!("first request was not completed"),
    }
    assert!(second.slot.lock().unwrap().is_none());

    assert!(complete_pending(&bridge, "first", ok_response(500)));
    match first.slot.lock().unwrap().clone() {
        Some(IpcCompletion::Result(response)) => assert_eq!(response.status, 200),
        _ => panic!("duplicate completion replaced the first result"),
    }
    assert!(!complete_pending(&bridge, "missing", ok_response(200)));
}

#[test]
fn cancel_pending_completes_cancelled_and_removes_the_id() {
    let bridge = IpcBridge::default();
    let pending = register_pending(&bridge, "target");

    assert!(cancel_pending(
        &bridge,
        "target",
        "IPC_CANCELLED",
        "request cancelled"
    ));
    match pending.slot.lock().unwrap().clone() {
        Some(IpcCompletion::Error(error)) => assert_eq!(error.code, "IPC_CANCELLED"),
        _ => panic!("pending request was not cancelled"),
    }
    assert!(!bridge.pending.lock().unwrap().contains_key("target"));
    assert!(!cancel_pending(
        &bridge,
        "target",
        "IPC_CANCELLED",
        "request cancelled"
    ));
}

#[test]
fn backend_exit_fails_every_pending_request() {
    let bridge = IpcBridge::default();
    bridge.exited.store(false, Ordering::Release);
    let first = register_pending(&bridge, "first");
    let second = register_pending(&bridge, "second");

    fail_all_pending(&bridge, "BACKEND_EXITED", "backend worker exited");

    for pending in [first, second] {
        match pending.slot.lock().unwrap().clone() {
            Some(IpcCompletion::Error(error)) => assert_eq!(error.code, "BACKEND_EXITED"),
            _ => panic!("pending request survived backend exit"),
        }
    }
    assert!(bridge.exited.load(Ordering::Acquire));
    assert!(bridge.stdin.lock().unwrap().is_none());
    assert!(matches!(
        bridge.ready.0.lock().unwrap().as_ref(),
        Some(Err(_))
    ));
}

#[test]
fn base64_length_accounts_for_padding() {
    assert_eq!(base64_decoded_len(""), Some(0));
    assert_eq!(base64_decoded_len("TQ=="), Some(1));
    assert_eq!(base64_decoded_len("TWE="), Some(2));
    assert_eq!(base64_decoded_len("TWFu"), Some(3));
    assert_eq!(base64_decoded_len("abc"), None);
}

#[test]
fn upload_timeout_is_longer_and_callers_can_override() {
    assert_eq!(
        effective_timeout("GET", "/api/documents", None),
        IPC_DEFAULT_TIMEOUT
    );
    assert_eq!(
        effective_timeout("POST", IPC_UPLOAD_PATH, None),
        IPC_UPLOAD_TIMEOUT
    );
    assert_eq!(
        effective_timeout("post", IPC_UPLOAD_PATH, None),
        IPC_UPLOAD_TIMEOUT
    );
    assert_eq!(
        effective_timeout("GET", "/api/documents", Some(25)),
        Duration::from_millis(25)
    );
}

#[test]
fn ipc_paths_must_start_with_the_api_prefix() {
    assert!(validate_ipc_path("/api/documents").is_ok());
    let error = validate_ipc_path("/health").unwrap_err();
    assert_eq!(error.code, "IPC_INVALID_PATH");
    assert!(validate_ipc_path("/api").is_err());
}

#[test]
fn health_payload_requires_backend_identity() {
    assert_eq!(
        validate_health_payload(200, r#"{"status":"ok","service":"zhifan-backend"}"#),
        Ok(true)
    );
    assert!(
        validate_health_payload(503, r#"{"status":"ok","service":"zhifan-backend"}"#).is_err()
    );
    assert!(validate_health_payload(200, r#"{"status":"ok","service":"other"}"#).is_err());
    assert!(validate_health_payload(200, "not-json").is_err());
}

fn owned_grandchild_fixture(
    state: &SharedBackendState,
    crash_backend: bool,
) -> std::sync::mpsc::Receiver<()> {
    // The grandchild keeps stderr on the fixture's stdout pipe, so EOF proves
    // the whole tree is gone after the fixture kills its own process group.
    let fixture = r#"
import os, signal, subprocess, sys, threading, time
if os.name == 'posix':
    def stop_group():
        try:
            os.killpg(os.getpgrp(), signal.SIGKILL)
        except ProcessLookupError:
            pass
    def watch():
        sys.stdin.buffer.read(1)
        stop_group()
    threading.Thread(target=watch, daemon=True).start()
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
    cmd.args(["-u", "-c", fixture, if crash_backend { "crash" } else { "wait" }])
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    let mut child = spawn_owned_process(state, &mut cmd).unwrap();
    let stdout = child.stdout.take().unwrap();
    let stdin = child.stdin.take();
    {
        let mut locked = state.lock().unwrap();
        *locked.ipc.stdin.lock().unwrap() = stdin;
        locked.ipc.exited.store(false, Ordering::Release);
        locked.child = Some(child);
    }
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
                // Simulate the desktop process closing the worker's stdin.
                *state.lock().unwrap().ipc.stdin.lock().unwrap() = None;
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
                derive_backend_status(false, locked.last_exit_code, locked.last_error.clone()).0,
                "error"
            );
        } else {
            assert_eq!(locked.last_exit_code, None);
            assert_eq!(locked.last_error, None);
            assert_eq!(
                derive_backend_status(false, locked.last_exit_code, locked.last_error.clone()).0,
                "stopped"
            );
        }
        drop(locked);
        assert!(
            foreign.try_wait().unwrap().is_none(),
            "foreign process must survive"
        );
    }
    stop_backend_internal(&state).unwrap();
    assert!(foreign.try_wait().unwrap().is_none());
    drop(foreign.stdin.take());
    assert!(foreign.wait().unwrap().success());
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
    cmd.args(["-u", "-c", fixture]).stdout(Stdio::piped());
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
fn windows_native_exception_code_is_preserved() {
    let state = lifecycle_test_state();
    let python = test_python();
    let mut cmd = Command::new(&python);
    cmd.args([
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

#[cfg(unix)]
#[test]
fn unix_backend_spawn_failure_is_reported() {
    let state = lifecycle_test_state();
    let mut cmd = Command::new("/nonexistent/zhifan-test-python");
    let error = spawn_owned_process(&state, &mut cmd).unwrap_err();
    assert!(!error.is_empty());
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
    let state = test_state();
    cleanup_backend(&state, "first call");
    cleanup_backend(&state, "second call");
    assert!(state.lock().unwrap().child.is_none());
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
fn concurrent_start_reports_starting() {
    let state = test_state();
    state.lock().unwrap().start_in_progress = true;
    let result = start_backend_internal(&state);
    assert!(result.is_ok());
    assert!(result.unwrap().contains("starting"));
    state.lock().unwrap().start_in_progress = false;
}

#[test]
fn backend_status_prefers_last_error_over_generic_stopped_state() {
    let status = derive_backend_status(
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

#[test]
fn cancel_before_send_fails_the_next_call_with_cancelled() {
    let state = test_state();
    state
        .lock()
        .unwrap()
        .ipc
        .exited
        .store(false, Ordering::Release);
    ipc_cancel_internal(&state, "early");
    let request = IpcRequest {
        method: "GET".to_string(),
        path: "/api/documents".to_string(),
        query: None,
        json: None,
        form: None,
        timeout_ms: None,
    };
    let error = ipc_call(&state, "early".to_string(), request, false).unwrap_err();
    assert_eq!(error.code, "IPC_CANCELLED");
}

#[test]
fn validate_ipc_path_rejects_dot_segments_that_leave_the_api_namespace() {
    assert!(validate_ipc_path("/api/documents").is_ok());
    assert!(validate_ipc_path("/api/../health").is_err());
    assert!(validate_ipc_path("/api/./documents").is_err());
    assert!(validate_ipc_path("/health").is_err());
}

// ---------------------------------------------------------------------------
// Window geometry persistence
// ---------------------------------------------------------------------------

fn monitor(x: i32, y: i32, width: u32, height: u32) -> MonitorBounds {
    MonitorBounds {
        x,
        y,
        width,
        height,
    }
}

fn saved_window(
    x: Option<i32>,
    y: Option<i32>,
    width: u32,
    height: u32,
    maximized: bool,
) -> WindowState {
    WindowState {
        x,
        y,
        width,
        height,
        maximized,
    }
}

#[test]
fn window_state_falls_back_to_default_when_missing() {
    assert_eq!(
        resolve_window_state(None, &[monitor(0, 0, 1920, 1080)]),
        RestoredWindowState::default()
    );
    assert_eq!(RestoredWindowState::default().width, 1200);
    assert_eq!(RestoredWindowState::default().height, 800);
    assert!(!RestoredWindowState::default().maximized);
    assert!(!RestoredWindowState::default().from_saved);
}

#[test]
fn window_state_falls_back_when_dimensions_are_impossible() {
    let monitors = [monitor(0, 0, 1920, 1080)];

    // A non-maximized state without a position is not a usable position.
    assert_eq!(
        resolve_window_state(
            Some(saved_window(None, None, 1200, 800, false)),
            &monitors,
        ),
        RestoredWindowState::default()
    );

    for (width, height) in [(0, 0), (10, 10), (319, 800), (1200, 239)] {
        assert_eq!(
            resolve_window_state(
                Some(saved_window(Some(10), Some(10), width, height, false)),
                &monitors,
            ),
            RestoredWindowState::default(),
            "dimensions {width}x{height} must not be restored"
        );
    }
}

#[test]
fn window_state_falls_back_when_position_is_outside_every_monitor() {
    let monitors = [monitor(0, 0, 1920, 1080)];

    // Entirely off-screen (the classic "changed monitor" case).
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(5000), Some(4000), 1200, 800, true)),
            &monitors,
        ),
        RestoredWindowState::default()
    );

    // Only a 20x10 sliver visible: not enough to grab, so still off-screen.
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(1900), Some(1070), 1200, 800, false)),
            &monitors,
        ),
        RestoredWindowState::default()
    );

    // No monitors at all is treated like an untrusted position.
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), Some(100), 1200, 800, false)),
            &[],
        ),
        RestoredWindowState::default()
    );

    // Half a position is not a position.
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), None, 1200, 800, false)),
            &monitors,
        ),
        RestoredWindowState::default()
    );
}

#[test]
fn window_state_restores_visible_geometry_and_maximized_flag() {
    let monitors = [monitor(0, 0, 1920, 1080)];

    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), Some(50), 1000, 700, true)),
            &monitors,
        ),
        RestoredWindowState {
            x: Some(100),
            y: Some(50),
            width: 1000,
            height: 700,
            maximized: true,
            from_saved: true,
        }
    );

    // Negative coordinates are valid when they still overlap a monitor
    // (secondary display to the left of the primary one).
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(-800), Some(0), 1200, 800, false)),
            &[monitor(-1920, 0, 1920, 1080), monitors[0]],
        )
        .from_saved,
        true
    );
}

#[test]
fn window_state_roundtrips_through_json() {
    let saved = saved_window(Some(-120), Some(48), 1440, 900, true);

    let json = serde_json::to_string(&saved).unwrap();
    assert_eq!(parse_window_state(&json), Some(saved));
}

#[test]
fn window_state_corrupt_file_is_ignored_without_panic() {
    for text in ["", "not json", "{", "null", "[]", "{\"width\":\"wide\"}"] {
        assert_eq!(parse_window_state(text), None, "input: {text}");
    }

    // Reading a file that does not exist must degrade silently, not panic.
    let missing = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target")
        .join(format!("missing-window-state-{}.json", std::process::id()));
    assert_eq!(load_window_state(&missing), None);
}

#[test]
fn window_state_file_roundtrips_and_ignores_corrupt_bytes() {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target")
        .join("window-state-tests");
    let path = dir.join(format!("state-{}.json", std::process::id()));
    let saved = saved_window(Some(64), Some(32), 1280, 720, false);

    write_window_state(&path, &saved).unwrap();
    assert_eq!(load_window_state(&path), Some(saved));

    // A truncated/hand-edited file degrades to the default, never panics.
    std::fs::write(&path, "{ not valid json").unwrap();
    assert_eq!(load_window_state(&path), None);

    let _ = std::fs::remove_file(&path);
}
