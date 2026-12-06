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
    // The fallback must stay strictly above the largest backend budget that does
    // not declare one: a single model call with a 30 s HTTP timeout (#149 R-02).
    // A literal here, so lowering it back to the backend's own 30 s turns red.
    assert_eq!(
        effective_timeout("POST", "/api/agent/runs", None),
        Duration::from_secs(60)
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
fn exit_requested_and_exit_map_to_the_exit_chain_events() {
    assert_eq!(
        exit_chain_diag(ExitChainEvent::ExitRequested),
        DiagEvent::AppExitRequested
    );
    assert_eq!(exit_chain_diag(ExitChainEvent::Exit), DiagEvent::ProcessExit);
}

#[test]
fn exit_request_is_recorded_once_per_process() {
    let requested = AtomicBool::new(false);
    assert_eq!(
        exit_chain_record(ExitChainEvent::ExitRequested, &requested),
        Some(DiagEvent::AppExitRequested)
    );
    // Both Tauri paths (programmatic `exit` and "last window destroyed") can
    // report the same request; the second report must not add a second line.
    assert_eq!(
        exit_chain_record(ExitChainEvent::ExitRequested, &requested),
        None
    );
    // The process exit itself is always recorded.
    assert_eq!(
        exit_chain_record(ExitChainEvent::Exit, &requested),
        Some(DiagEvent::ProcessExit)
    );
}

#[test]
fn exit_event_is_recognised_on_the_run_loop_and_other_events_are_not() {
    assert_eq!(
        exit_chain_event(&tauri::RunEvent::Exit),
        Some(ExitChainEvent::Exit)
    );
    assert_eq!(exit_chain_event(&tauri::RunEvent::Ready), None);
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
    monitor_with_work_area(x, y, width, height, x, y, width, height)
}

fn monitor_with_work_area(
    x: i32,
    y: i32,
    width: u32,
    height: u32,
    work_x: i32,
    work_y: i32,
    work_width: u32,
    work_height: u32,
) -> MonitorBounds {
    MonitorBounds {
        x,
        y,
        width,
        height,
        work_area_x: work_x,
        work_area_y: work_y,
        work_area_width: work_width,
        work_area_height: work_height,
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

fn shipped_default_state() -> RestoredWindowState {
    RestoredWindowState {
        x: None,
        y: None,
        width: 1200,
        height: 800,
        maximized: false,
        from_saved: false,
    }
}

fn normal_snapshot(x: i32, y: i32, width: u32, height: u32) -> WindowSnapshot {
    WindowSnapshot {
        outer_position: Some((x, y)),
        inner_size: Some((width, height)),
        maximized: false,
        minimized: false,
    }
}

fn test_state_path_in(directory: &str, name: &str) -> PathBuf {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target")
        .join("window-state-tests")
        .join(directory);
    std::fs::create_dir_all(&dir).unwrap();
    dir.join(format!("{}-{}.json", name, std::process::id()))
}

fn test_state_path(name: &str) -> PathBuf {
    test_state_path_in("main", name)
}

#[test]
fn window_state_falls_back_to_default_when_missing() {
    assert_eq!(
        resolve_window_state(None, &[monitor(0, 0, 1920, 1080)]),
        RestoredWindowState {
            x: None,
            y: None,
            width: 1200,
            height: 800,
            maximized: false,
            from_saved: false,
        }
    );
}

#[test]
fn window_state_falls_back_when_dimensions_are_impossible() {
    let monitors = [monitor(0, 0, 1920, 1080)];

    // A non-maximized state without a position is not a usable position.
    assert_eq!(
        resolve_window_state(Some(saved_window(None, None, 1200, 800, false)), &monitors),
        shipped_default_state()
    );

    for (width, height) in [(0, 0), (10, 10), (319, 800), (1200, 239)] {
        assert_eq!(
            resolve_window_state(
                Some(saved_window(Some(10), Some(10), width, height, false)),
                &monitors,
            ),
            shipped_default_state(),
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
        shipped_default_state()
    );

    // y=-700 / height 800 exposes only the bottom 100px: the title bar is
    // above the screen, so this position is unusable.
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), Some(-700), 1200, 800, false)),
            &monitors,
        ),
        shipped_default_state()
    );

    // At the right edge only a narrow sliver remains; not enough title bar.
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(1900), Some(50), 1200, 800, false)),
            &monitors,
        ),
        shipped_default_state()
    );

    // No monitors at all is treated like an untrusted position.
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), Some(100), 1200, 800, false)),
            &[],
        ),
        shipped_default_state()
    );

    // Half a position is not a position.
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), None, 1200, 800, false)),
            &monitors,
        ),
        shipped_default_state()
    );
}

#[test]
fn window_state_validates_the_titlebar_against_the_work_area() {
    // Top taskbar: the work area starts at y=40. A title bar at y=0 would sit
    // under the taskbar, so the defaults win; y=40 is usable.
    let top_taskbar = monitor_with_work_area(0, 0, 1920, 1080, 0, 40, 1920, 1040);
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), Some(0), 1200, 800, false)),
            &[top_taskbar],
        ),
        shipped_default_state()
    );
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), Some(40), 1200, 800, false)),
            &[top_taskbar],
        ),
        RestoredWindowState {
            x: Some(100),
            y: Some(40),
            width: 1200,
            height: 800,
            maximized: false,
            from_saved: true,
        }
    );

    // Bottom taskbar: the work area ends at y=1040. A title bar that starts
    // there extends below the work area and is rejected.
    let bottom_taskbar = monitor_with_work_area(0, 0, 1920, 1080, 0, 0, 1920, 1040);
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), Some(1040), 1200, 800, false)),
            &[bottom_taskbar],
        ),
        shipped_default_state()
    );
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), Some(1000), 1200, 800, false)),
            &[bottom_taskbar],
        ),
        RestoredWindowState {
            x: Some(100),
            y: Some(1000),
            width: 1200,
            height: 800,
            maximized: false,
            from_saved: true,
        }
    );

    // Work area narrower than the monitor (side dock): the title bar must
    // still have at least 120px inside the work area horizontally.
    let side_dock = monitor_with_work_area(0, 0, 1920, 1080, 100, 0, 1720, 1080);
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(-1200), Some(50), 1200, 800, false)),
            &[side_dock],
        ),
        shipped_default_state()
    );

    // Only the top strip is on screen: the body hangs below the work area,
    // but the title bar is still fully reachable, so this stays usable.
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(100), Some(1048), 1200, 800, false)),
            &[top_taskbar],
        ),
        RestoredWindowState {
            x: Some(100),
            y: Some(1048),
            width: 1200,
            height: 800,
            maximized: false,
            from_saved: true,
        }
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

    // Negative coordinates are valid when the title bar overlaps a monitor
    // to the left of the primary one.
    assert_eq!(
        resolve_window_state(
            Some(saved_window(Some(-800), Some(0), 1200, 800, false)),
            &[monitor(-1920, 0, 1920, 1080), monitors[0]],
        ),
        RestoredWindowState {
            x: Some(-800),
            y: Some(0),
            width: 1200,
            height: 800,
            maximized: false,
            from_saved: true,
        }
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
    let path = test_state_path("roundtrip");
    let saved = saved_window(Some(64), Some(32), 1280, 720, false);

    write_window_state_now(&path, &saved).unwrap();
    assert_eq!(load_window_state(&path), Some(saved));

    // A truncated/hand-edited file degrades to the default, never panics.
    std::fs::write(&path, "{ not valid json").unwrap();
    assert_eq!(load_window_state(&path), None);

    let _ = std::fs::remove_file(&path);
}

#[test]
fn window_state_cleans_up_stale_process_temp_file() {
    // Its own directory: the temp name is process-wide, so cleaning it here
    // must not race another test's in-flight write.
    let path = test_state_path_in("cleanup", "stale-temp");
    let temp = window_state_temp_path(&path).unwrap();
    std::fs::write(&temp, "stale").unwrap();

    cleanup_stale_window_state_temp(&path);

    assert!(!temp.exists());
    // Calling it again for an already-clean directory must stay silent.
    cleanup_stale_window_state_temp(&path);
    let _ = std::fs::remove_file(&path);
}

#[test]
fn window_state_record_skips_minimized_snapshots() {
    let tracker = Arc::new(WindowStateTracker::new(Some(PathBuf::from("unused-window-state.json"))));
    let before = saved_window(Some(100), Some(50), 1000, 700, false);
    tracker.set_last_normal(Some(before));

    let mut minimized = normal_snapshot(-32000, -32000, 0, 0);
    minimized.minimized = true;
    record_window_snapshot(&tracker, minimized, false);

    let inner = tracker.inner.lock().unwrap();
    assert_eq!(inner.last_normal, Some(before));
    assert_eq!(inner.pending, None);
    assert_eq!(inner.revision, 0);
    assert!(!inner.writing);
}

#[test]
fn window_state_record_while_write_is_in_flight_does_not_spawn_a_second_writer() {
    let tracker = Arc::new(WindowStateTracker::new(Some(PathBuf::from("unused-window-state.json"))));
    {
        let mut inner = tracker.inner.lock().unwrap();
        inner.writing = true;
    }
    let next = saved_window(Some(120), Some(60), 1100, 720, false);

    record_window_geometry_inner(&tracker, next, true);

    let inner = tracker.inner.lock().unwrap();
    assert!(inner.writing, "the in-flight writer must remain the only writer");
    assert_eq!(inner.pending, Some(next));
    assert_eq!(inner.last_normal, Some(next));
    assert_eq!(inner.revision, 1);
}

#[test]
fn window_state_debounce_merges_revisions_and_writes_only_the_latest() {
    let tracker = Arc::new(WindowStateTracker::new(Some(PathBuf::from("unused-window-state.json"))));
    let first = saved_window(Some(10), Some(10), 1000, 700, false);
    let latest = saved_window(Some(200), Some(120), 1300, 780, false);
    record_window_geometry_inner(&tracker, first, false);
    record_window_geometry_inner(&tracker, latest, false);
    let mut seen_revision = 1;
    let written = std::cell::RefCell::new(Vec::new());
    let mut writer = |_path: &Path, state: &WindowState| {
        written.borrow_mut().push(*state);
        Ok(())
    };

    assert_eq!(
        debounce_step(&tracker, &mut seen_revision, &mut writer),
        DebounceStep::Wait
    );
    assert!(written.borrow().is_empty());
    assert_eq!(
        debounce_step(&tracker, &mut seen_revision, &mut writer),
        DebounceStep::Stop
    );

    assert_eq!(*written.borrow(), vec![latest]);
}

#[test]
fn window_state_debounce_short_circuits_after_close() {
    let tracker = Arc::new(WindowStateTracker::new(Some(PathBuf::from("unused-window-state.json"))));
    record_window_geometry_inner(
        &tracker,
        saved_window(Some(10), Some(10), 1000, 700, false),
        false,
    );
    tracker.inner.lock().unwrap().closed = true;
    let mut seen_revision = 1;
    let mut written = Vec::new();
    let mut writer = |_path: &Path, state: &WindowState| {
        written.push(*state);
        Ok(())
    };

    assert_eq!(
        debounce_step(&tracker, &mut seen_revision, &mut writer),
        DebounceStep::Stop
    );

    assert!(written.is_empty());
    assert!(!tracker.inner.lock().unwrap().writing);
}

#[test]
fn window_state_close_wins_over_a_late_debounce_write() {
    let path = test_state_path("last-writer-wins");
    let tracker = Arc::new(WindowStateTracker::new(Some(path.clone())));
    record_window_geometry_inner(
        &tracker,
        saved_window(Some(10), Some(10), 1000, 700, false),
        false,
    );
    tracker.inner.lock().unwrap().writing = true;
    let final_snapshot = normal_snapshot(5, 5, 900, 650);
    let final_state = saved_window(Some(5), Some(5), 900, 650, false);
    let mut seen_revision = 1;
    let mut writer = |path: &Path, stale: &WindowState| {
        // Simulate the user closing while this stale write is in flight: the
        // close-time snapshot must land last and the stale write must be
        // rejected once `closed` is set.
        persist_window_state_snapshot(&tracker, final_snapshot);
        write_window_state_if_open(&tracker, path, stale)
    };

    assert_eq!(
        debounce_step(&tracker, &mut seen_revision, &mut writer),
        DebounceStep::Stop
    );

    assert_eq!(load_window_state(&path), Some(final_state));
    let _ = std::fs::remove_file(&path);
}

#[test]
fn window_state_capture_handles_maximized_and_minimized_branches() {
    let last_normal = saved_window(Some(100), Some(50), 1000, 700, false);

    let mut maximized = normal_snapshot(0, 0, 1920, 1080);
    maximized.maximized = true;
    assert_eq!(
        capture_window_state_from_snapshot(maximized, Some(last_normal)),
        Some(saved_window(Some(100), Some(50), 1000, 700, true))
    );

    let mut minimized = normal_snapshot(-32000, -32000, 0, 0);
    minimized.minimized = true;
    assert_eq!(
        capture_window_state_from_snapshot(minimized, Some(last_normal)),
        Some(last_normal)
    );
    assert_eq!(
        capture_window_state_from_snapshot(minimized, None),
        None
    );

    // Fresh maximized window with no normal geometry: default shape + flag.
    assert_eq!(
        capture_window_state_from_snapshot(maximized, None),
        Some(saved_window(None, None, 1200, 800, true))
    );

    // A normal snapshot is captured as-is.
    assert_eq!(
        capture_window_state_from_snapshot(normal_snapshot(12, 34, 1111, 777), Some(last_normal)),
        Some(saved_window(Some(12), Some(34), 1111, 777, false))
    );
}

#[test]
fn window_state_close_while_minimized_writes_pre_minimize_geometry() {
    let path = test_state_path("minimized-close");
    let tracker = Arc::new(WindowStateTracker::new(Some(path.clone())));
    let before = saved_window(Some(100), Some(50), 1000, 700, false);
    tracker.set_last_normal(Some(before));
    let mut minimized = normal_snapshot(-32000, -32000, 0, 0);
    minimized.minimized = true;

    persist_window_state_snapshot(&tracker, minimized);

    assert_eq!(load_window_state(&path), Some(before));
    assert!(tracker.is_closed());
    let _ = std::fs::remove_file(&path);
}

#[test]
fn window_state_close_while_maximized_keeps_pre_maximize_geometry_and_flag() {
    let path = test_state_path("maximized-close");
    let tracker = Arc::new(WindowStateTracker::new(Some(path.clone())));
    let before = saved_window(Some(100), Some(50), 1000, 700, false);
    tracker.set_last_normal(Some(before));
    let mut maximized = normal_snapshot(0, 0, 1920, 1080);
    maximized.maximized = true;

    persist_window_state_snapshot(&tracker, maximized);

    assert_eq!(
        load_window_state(&path),
        Some(saved_window(Some(100), Some(50), 1000, 700, true))
    );
    let _ = std::fs::remove_file(&path);
}

#[test]
fn choose_logical_inner_size_prefers_gtk_content_size_and_falls_back_cleanly() {
    assert_eq!(
        choose_logical_inner_size(Some((1024, 700)), Some((1076, 799)), 1.0),
        Some((1024, 700))
    );
    assert_eq!(
        choose_logical_inner_size(Some((1024, 700)), Some((2152, 1598)), 2.0),
        Some((1024, 700))
    );
    for bad in [None, Some((0, 0)), Some((1024, 0)), Some((-1, 700))] {
        assert_eq!(
            choose_logical_inner_size(bad, Some((2048, 1400)), 2.0),
            Some((1024, 700))
        );
    }
    assert_eq!(choose_logical_inner_size(None, None, 1.0), None);
    assert_eq!(choose_logical_inner_size(Some((-1, 700)), None, 1.0), None);
}

#[test]
fn backend_dump_header_is_first_and_lines_stay_oldest_first() {
    let lines = vec![
        "[backend] Worker spawned (IPC)".to_string(),
        "[backend:stderr] RuntimeError: Could not determine home directory.".to_string(),
    ];

    let text = render_backend_dump("BACKEND_START_FAILED: worker exited", &lines);

    assert!(text.starts_with("[start-failed] BACKEND_START_FAILED: worker exited\n"));
    let body: Vec<&str> = text.lines().skip(1).collect();
    assert_eq!(body, lines);
}

#[test]
fn backend_dump_keeps_the_newest_lines_when_it_overflows() {
    let oldest = "older line that must not survive the cap".to_string();
    let mut lines = vec![oldest];
    let filler = "x".repeat(1024);
    for _ in 0..(BACKEND_DUMP_MAX_BYTES / filler.len() + 8) {
        lines.push(filler.clone());
    }
    let newest = "[backend:stderr] last line before exit".to_string();
    lines.push(newest.clone());

    let text = render_backend_dump("BACKEND_START_FAILED", &lines);

    assert!(text.len() <= BACKEND_DUMP_MAX_BYTES);
    assert!(!text.contains("older line that must not survive"));
    assert!(text.ends_with(&format!("{}\n", newest)));
}
