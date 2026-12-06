//! Worker-generation lifecycle: one stdout pipe, one bridge, one owner.
//!
//! These two properties cannot be seen from a single happy-path call: both only
//! break when a second actor (a replaced worker's reader thread, a concurrent
//! status poll) runs next to a live one. Each test here starts that second actor
//! for real — a dying process for the reader thread, a polling thread for the
//! status query — instead of asserting the shape of the source.

use super::*;

/// A worker that prints one protocol frame and exits: its stdout delivers the
/// frame and then EOF, which is the shape a worker leaves behind when it dies.
fn dying_worker_stdout(script: &str) -> (Child, ChildStdout) {
    let mut child = Command::new(test_python())
        .args(["-u", "-c", script])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    let stdout = child.stdout.take().unwrap();
    (child, stdout)
}

/// A live worker's stdin has to be a real pipe for "was it released?" to mean
/// anything, so this child just holds one open.
fn stdin_holder() -> Child {
    Command::new(test_python())
        .args(["-u", "-c", "import sys; sys.stdin.read()"])
        .stdin(Stdio::piped())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .unwrap()
}

fn wait_for_completion(pending: &PendingRequest, timeout: Duration) {
    let deadline = Instant::now() + timeout;
    while pending.slot.lock().unwrap().is_none() {
        assert!(
            Instant::now() < deadline,
            "the reader thread never served its own generation"
        );
        std::thread::sleep(Duration::from_millis(5));
    }
}

fn wait_until(mut condition: impl FnMut() -> bool, timeout: Duration, message: &str) {
    let deadline = Instant::now() + timeout;
    while !condition() {
        assert!(Instant::now() < deadline, "{}", message);
        std::thread::sleep(Duration::from_millis(10));
    }
}

#[test]
fn an_exited_previous_worker_does_not_clear_the_live_generation() {
    let state = test_state();
    let live = ipc_bridge(&state);
    live.exited.store(false, Ordering::Release);
    let mut holder = stdin_holder();
    *live.stdin.lock().unwrap() = holder.stdin.take();

    // The generation that is going away owns its own bridge, its own pending map
    // and its own stdin, exactly as `start_backend_internal` installs them.
    let previous = IpcBridge::default();
    previous.exited.store(false, Ordering::Release);
    let own_request = register_pending(&previous, "own-request");
    let marker = register_pending(&previous, "marker");

    // Requests the live worker still owes its callers.
    let in_flight = register_pending(&live, "in-flight");

    let (mut dead, stdout) = dying_worker_stdout(
        r#"print('{"op":"result","id":"marker","status":204,"contentType":"","body":""}')"#,
    );
    read_worker_stdout(stdout, Arc::clone(&state), previous.clone());

    // The marker completing proves the reader served its own pipe and is about to
    // hit EOF.
    wait_for_completion(&marker, Duration::from_secs(10));
    dead.wait().unwrap();
    // The EOF outcome runs right after the loop; give it room to be wrong.
    std::thread::sleep(Duration::from_millis(200));

    let own_failed = own_request.slot.lock().unwrap().is_some();
    let previous_exited = previous.exited.load(Ordering::Acquire);
    let in_flight_completed = in_flight.slot.lock().unwrap().is_some();
    let exited = live.exited.load(Ordering::Acquire);
    let stdin_released = live.stdin.lock().unwrap().is_none();
    let ready_failed = live.ready.0.lock().unwrap().is_some();
    let _ = holder.kill();
    let _ = holder.wait();

    assert!(
        own_failed && previous_exited,
        "an exited worker must still settle the requests of its own generation"
    );
    assert!(
        !in_flight_completed,
        "an exited previous worker completed a request of the live generation"
    );
    assert!(
        !exited,
        "an exited previous worker marked the live generation as exited"
    );
    assert!(
        !stdin_released,
        "an exited previous worker released the live generation's stdin"
    );
    assert!(
        !ready_failed,
        "an exited previous worker settled the live generation's ready slot"
    );
}

/// Minimal IPC worker: reports ready, answers the health probe, and leaves a
/// while after `shutdown` so a status poll can run while the stop is in flight.
const STOP_FIXTURE: &str = r#"
import json, sys, time
out = sys.stdout
out.write(json.dumps({"op": "ready", "protocol": 1, "pid": 0}) + "\n")
out.flush()
for line in sys.stdin:
    message = json.loads(line)
    if message.get("op") == "shutdown":
        time.sleep(float(sys.argv[1]))
        break
    if message.get("op") == "call":
        out.write(json.dumps({
            "op": "result",
            "id": message["id"],
            "status": 200,
            "contentType": "application/json",
            "body": json.dumps({"status": "ok", "service": "zhifan-backend"}),
        }) + "\n")
        out.flush()
sys.exit(0)
"#;

fn attach_fixture_worker(state: &SharedBackendState, shutdown_delay_seconds: f64) {
    let mut cmd = Command::new(test_python());
    cmd.args([
        "-u",
        "-c",
        STOP_FIXTURE,
        &shutdown_delay_seconds.to_string(),
    ]);
    let mut child = spawn_owned_process(state, &mut cmd).unwrap();
    let stdout = child.stdout.take().unwrap();
    let stdin = child.stdin.take();
    let bridge = {
        let mut locked = state.lock().unwrap();
        *locked.ipc.stdin.lock().unwrap() = stdin;
        locked.ipc.exited.store(false, Ordering::Release);
        locked.child = Some(child);
        locked.ipc.clone()
    };
    read_worker_stdout(stdout, Arc::clone(state), bridge.clone());
    wait_until(
        || bridge.ready.0.lock().unwrap().is_some(),
        Duration::from_secs(10),
        "the fixture worker never reported ready",
    );
}

#[test]
fn polling_status_during_a_normal_stop_never_reports_error() {
    let state = lifecycle_test_state();
    attach_fixture_worker(&state, 0.2);

    let observed: Arc<Mutex<Vec<String>>> = Arc::new(Mutex::new(Vec::new()));
    let polling = Arc::new(AtomicBool::new(true));
    let poller = {
        let state = Arc::clone(&state);
        let observed = Arc::clone(&observed);
        let polling = Arc::clone(&polling);
        std::thread::spawn(move || {
            while polling.load(Ordering::Acquire) {
                if let Ok(value) = backend_status_internal(&state) {
                    if let Some(status) = value.get("status").and_then(|s| s.as_str()) {
                        observed.lock().unwrap().push(status.to_string());
                    }
                }
            }
        })
    };

    wait_until(
        || {
            observed
                .lock()
                .unwrap()
                .iter()
                .any(|status| status == "running")
        },
        Duration::from_secs(10),
        "the poller never observed a running worker",
    );

    stop_backend_internal(&state).unwrap();
    polling.store(false, Ordering::Release);
    poller.join().unwrap();

    let seen = observed.lock().unwrap().clone();
    let final_status = backend_status_internal(&state).unwrap();
    let final_status = final_status["status"]
        .as_str()
        .unwrap_or("missing")
        .to_string();
    assert!(
        !seen.iter().any(|status| status == "error"),
        "a stop the user asked for was reported as an error: {:?}",
        seen
    );
    assert_eq!(
        final_status, "stopped",
        "a stopped backend must not read as a failure; observed {:?}",
        seen
    );
}

/// A worker that records every frame it reads, and reports ready only after
/// `sys.argv[2]` seconds. Reading starts immediately, so an empty report proves
/// the desktop wrote nothing.
const RECORDING_FIXTURE: &str = r#"
import json, sys, threading, time
out = sys.stdout
report = open(sys.argv[1], "a", buffering=1)


def report_ready():
    time.sleep(float(sys.argv[2]))
    out.write(json.dumps({"op": "ready", "protocol": 1, "pid": 0}) + "\n")
    out.flush()


threading.Thread(target=report_ready, daemon=True).start()
for line in sys.stdin:
    report.write(line)
    report.flush()
    message = json.loads(line)
    if message.get("op") == "call":
        out.write(json.dumps({
            "op": "result",
            "id": message["id"],
            "status": 200,
            "contentType": "application/json",
            "body": "{}",
        }) + "\n")
        out.flush()
    if message.get("op") == "shutdown":
        break
sys.exit(0)
"#;

/// Spawn `RECORDING_FIXTURE` and install it as the running generation.
fn attach_recording_worker(state: &SharedBackendState, report: &Path, ready_after: f64) -> Child {
    let mut child = Command::new(test_python())
        .args([
            "-u",
            "-c",
            RECORDING_FIXTURE,
            &report.display().to_string(),
            &ready_after.to_string(),
        ])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .unwrap();
    let stdout = child.stdout.take().unwrap();
    let stdin = child.stdin.take();
    let bridge = {
        let mut locked = state.lock().unwrap();
        *locked.ipc.stdin.lock().unwrap() = stdin;
        locked.ipc.exited.store(false, Ordering::Release);
        locked.ipc.clone()
    };
    read_worker_stdout(stdout, Arc::clone(state), bridge);
    child
}

fn report_path(name: &str) -> PathBuf {
    let dir = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("target")
        .join("ipc-generation-tests");
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join(format!("{}-{}.ndjson", name, std::process::id()));
    let _ = std::fs::remove_file(&path);
    path
}

fn recorded_frames(report: &Path) -> Vec<serde_json::Value> {
    std::fs::read_to_string(report)
        .unwrap_or_default()
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect()
}

fn ipc_test_request(method: &str, path: &str, timeout_ms: Option<u64>) -> IpcRequest {
    IpcRequest {
        method: method.to_string(),
        path: path.to_string(),
        query: None,
        json: None,
        form: None,
        timeout_ms,
    }
}

#[test]
fn a_call_waits_for_the_ready_handshake_before_it_writes_anything() {
    let state = test_state();
    let report = report_path("waits-for-ready");
    let mut child = attach_recording_worker(&state, &report, 30.0);

    // The worker is alive and its stdin is open, but it is not ready yet.
    let error = ipc_call(
        &state,
        "too-early".to_string(),
        ipc_test_request("GET", "/api/documents", Some(200)),
        false,
    )
    .expect_err("a call must not hang on a worker that never reports ready");
    assert_eq!(error.code, "BACKEND_START_FAILED");

    let _ = child.kill();
    let _ = child.wait();
    assert!(
        recorded_frames(&report).is_empty(),
        "a call frame reached the worker before its ready handshake: {:?}",
        recorded_frames(&report)
    );
}

#[test]
fn the_default_timeout_budget_goes_over_the_wire() {
    let state = test_state();
    let report = report_path("wire-budget");
    let mut child = attach_recording_worker(&state, &report, 0.0);

    ipc_call(
        &state,
        "plain".to_string(),
        ipc_test_request("GET", "/api/documents", None),
        false,
    )
    .expect("a default call must be served");
    ipc_call(
        &state,
        "upload".to_string(),
        ipc_test_request("POST", IPC_UPLOAD_PATH, None),
        false,
    )
    .expect("a default upload must be served");

    let frames = recorded_frames(&report);
    let _ = child.kill();
    let _ = child.wait();
    let budgets: Vec<Option<u64>> = frames
        .iter()
        .map(|frame| frame.get("timeoutMs").and_then(|value| value.as_u64()))
        .collect();
    assert_eq!(
        budgets,
        vec![
            Some(IPC_DEFAULT_TIMEOUT.as_millis() as u64),
            Some(IPC_UPLOAD_TIMEOUT.as_millis() as u64),
        ],
        "the resolved budget has to reach the worker, not just the desktop timer"
    );
}
