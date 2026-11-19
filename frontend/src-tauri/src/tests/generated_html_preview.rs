//! Deterministic checks for the generated-HTML preview boundary.
//!
//! Every case gets its own throwaway directory under the OS temp dir; nothing
//! here touches the real application cache, and nothing here launches a browser.
//! What these tests *do* pin down is the exact bytes written to disk — including
//! the shell-injected CSP meta — plus the OS hand-off target. Launching a real
//! browser is a manual check (`docs/EXPLAINER_HTML_EXPORT.md` §6.3).

use super::*;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, SystemTime};

use explainer_artifact::{
    self, ArtifactError, ARTIFACT_FILE_PREFIX, ARTIFACT_FILE_SUFFIX, DIGEST_HEX_LEN,
    MAX_ARTIFACT_BYTES, MAX_RETAINED_ARTIFACTS, PREVIEW_CSP, PREVIEW_CSP_META_TAG,
};

static TEMP_SEQ: AtomicU64 = AtomicU64::new(0);

struct TempDir(PathBuf);

impl TempDir {
    fn new(label: &str) -> Self {
        let unique = TEMP_SEQ.fetch_add(1, Ordering::Relaxed);
        let dir = std::env::temp_dir().join(format!(
            "zhifan-preview-{}-{}-{}",
            std::process::id(),
            unique,
            label
        ));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).expect("temp preview dir");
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

/// The shape the frontend template emits: doctype, no scripts, escaped content.
fn template_document(marker: &str) -> String {
    format!(
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head><meta charset=\"utf-8\" /><title>{marker}</title></head>\n<body><main><h1>{marker}</h1><p>已转义 &amp; 安全</p></main></body>\n</html>"
    )
}

fn dir_names(dir: &Path) -> Vec<String> {
    let mut names: Vec<String> = std::fs::read_dir(dir)
        .expect("read preview dir")
        .flatten()
        .map(|entry| entry.file_name().to_string_lossy().to_string())
        .collect();
    names.sort();
    names
}

#[test]
fn empty_and_oversized_documents_are_rejected_before_any_write() {
    let temp = TempDir::new("limits");
    let dir = temp.path();

    assert_eq!(
        explainer_artifact::write_preview(dir, "").unwrap_err(),
        ArtifactError::Empty
    );

    let mut huge = template_document("big");
    huge.push_str(&"x".repeat(MAX_ARTIFACT_BYTES));
    match explainer_artifact::write_preview(dir, &huge) {
        Err(ArtifactError::TooLarge { bytes }) => assert_eq!(bytes, huge.len()),
        other => panic!("expected a size rejection, got {:?}", other.map(|w| w.bytes)),
    }

    // Nothing reached the disk: validation happens before `create_dir_all`.
    assert!(std::fs::read_dir(dir).expect("dir").next().is_none());
}

#[test]
fn only_the_apps_own_escaped_template_is_accepted() {
    let temp = TempDir::new("shape");
    let dir = temp.path();

    for rejected in [
        "hello".to_string(),
        "<html><body>no doctype</body></html>".to_string(),
        "<!doctype html><body>no html root</body>".to_string(),
    ] {
        assert_eq!(
            explainer_artifact::write_preview(dir, &rejected).unwrap_err(),
            ArtifactError::NotGeneratedTemplate,
            "accepted a document that is not the generated template: {rejected}"
        );
    }

    // Active content is never produced by the template; the structural guard in
    // `explainer_html` rejects these tags outright (see
    // `tests::explainer_html_guard` for the per-rule matrix).
    for marker in [
        "<script>alert(1)</script>",
        "<SCRIPT src=x>",
        "<iframe src=x>",
        "<object data=x>",
        "<embed src=x>",
        "<img src=https://evil.example/x.png>",
        "<meta http-equiv=refresh content=0>",
    ] {
        let mutated = template_document("tripwire").replace("</main>", &format!("{marker}</main>"));
        assert_eq!(
            explainer_artifact::write_preview(dir, &mutated).unwrap_err(),
            ArtifactError::NotGeneratedTemplate,
            "active content passed the tripwire: {marker}"
        );
    }

    // Escaped learner text is ordinary content and must stay accepted.
    let escaped = template_document("&lt;script&gt;alert(1)&lt;/script&gt;");
    let written = explainer_artifact::write_preview(dir, &escaped).expect("escaped text is fine");
    assert!(written.path.is_file());
}

#[test]
fn file_name_is_content_addressed_hex_and_cannot_leave_the_directory() {
    let one = template_document("一");
    let two = template_document("二");

    let name = explainer_artifact::artifact_file_name(&one);
    assert!(name.starts_with(ARTIFACT_FILE_PREFIX));
    assert!(name.ends_with(ARTIFACT_FILE_SUFFIX));
    let digest = name
        .trim_start_matches(ARTIFACT_FILE_PREFIX)
        .trim_end_matches(ARTIFACT_FILE_SUFFIX);
    assert_eq!(digest.len(), DIGEST_HEX_LEN);
    assert!(digest.bytes().all(|byte| byte.is_ascii_hexdigit()));
    assert_eq!(name, explainer_artifact::artifact_file_name(&one));
    assert_ne!(name, explainer_artifact::artifact_file_name(&two));
    // No separator can appear: the name is composed of a fixed prefix, hex and
    // a fixed suffix only.
    assert!(!name.contains('/') && !name.contains('\\'));

    assert!(explainer_artifact::is_managed_file_name(&name));
    for rejected in [
        "zhifan-explainer-.html".to_string(),
        format!("{}{}.html", ARTIFACT_FILE_PREFIX, "A".repeat(DIGEST_HEX_LEN)),
        format!("{}{}.html", ARTIFACT_FILE_PREFIX, "a".repeat(DIGEST_HEX_LEN - 1)),
        format!("{}{}.html", ARTIFACT_FILE_PREFIX, "a".repeat(DIGEST_HEX_LEN + 1)),
        format!("{}{}.html.tmp", ARTIFACT_FILE_PREFIX, "a".repeat(DIGEST_HEX_LEN)),
        format!("../{}{}.html", ARTIFACT_FILE_PREFIX, "a".repeat(DIGEST_HEX_LEN)),
        "other.html".to_string(),
    ] {
        assert!(
            !explainer_artifact::is_managed_file_name(&rejected),
            "unexpectedly treated as managed: {rejected}"
        );
    }
}

#[test]
fn writing_is_idempotent_and_repairs_a_truncated_previous_file() {
    let temp = TempDir::new("idempotent");
    let dir = temp.path();
    let html = template_document("重复点击");

    let first = explainer_artifact::write_preview(dir, &html).expect("first write");
    let stored = std::fs::read(&first.path).expect("stored document");
    assert_eq!(first.bytes, stored.len());
    assert_eq!(Some(first.bytes), std::fs::metadata(&first.path).ok().map(|meta| meta.len() as usize));
    assert!(first.path.is_file());
    assert_eq!(first.path.parent(), Some(dir));
    let original_modified = std::fs::metadata(&first.path).unwrap().modified().unwrap();

    std::thread::sleep(Duration::from_millis(20));
    let second = explainer_artifact::write_preview(dir, &html).expect("repeat write");
    assert_eq!(first.file_name, second.file_name);
    assert_eq!(
        std::fs::metadata(&second.path).unwrap().modified().unwrap(),
        original_modified,
        "identical content must not be rewritten on a repeat click"
    );
    assert_eq!(dir_names(dir), vec![first.file_name.clone()]);

    // A half-written file from a crashed run must not be served as a preview.
    std::fs::write(&second.path, b"truncated").unwrap();
    let repaired = explainer_artifact::write_preview(dir, &html).expect("repair write");
    assert_eq!(std::fs::read(&repaired.path).unwrap(), stored);
}

#[test]
fn retention_is_bounded_and_never_touches_unmanaged_entries() {
    let temp = TempDir::new("retention");
    let dir = temp.path();

    let unrelated = dir.join("notes.txt");
    std::fs::write(&unrelated, b"keep me").unwrap();
    let unrelated_dir = dir.join("nested");
    std::fs::create_dir_all(&unrelated_dir).unwrap();

    let mut names = Vec::new();
    for index in 0..(MAX_RETAINED_ARTIFACTS + 4) {
        let written = explainer_artifact::write_preview(dir, &template_document(&format!("{index}")))
            .expect("write preview");
        names.push(written.file_name);
        // Keep the ordering deterministic: retention sorts by mtime.
        std::thread::sleep(Duration::from_millis(5));
    }

    let managed: Vec<String> = dir_names(dir)
        .into_iter()
        .filter(|name| explainer_artifact::is_managed_file_name(name))
        .collect();
    assert_eq!(managed.len(), MAX_RETAINED_ARTIFACTS);
    // The newest document survives, the oldest ones are gone.
    assert!(managed.contains(names.last().unwrap()));
    assert!(!managed.contains(&names[0]));
    assert!(unrelated.is_file(), "unrelated file was removed");
    assert!(unrelated_dir.is_dir(), "unrelated directory was removed");
}

#[test]
fn staging_leftovers_are_kept_while_young_and_pruned_once_stale() {
    let temp = TempDir::new("staging");
    let dir = temp.path();
    let html = template_document("staging");

    // A staging file belonging to another in-flight document: the write below
    // must neither consume nor delete it.
    let other = explainer_artifact::artifact_file_name(&template_document("in flight"));
    let young = dir.join(format!(".{}.{}-{}.tmp", other, std::process::id(), 7));
    std::fs::write(&young, b"half").unwrap();

    explainer_artifact::write_preview(dir, &html).expect("write preview");
    assert!(young.is_file(), "young staging file must be left alone");

    let handle = std::fs::File::options().write(true).open(&young).unwrap();
    handle
        .set_modified(SystemTime::now() - Duration::from_secs(3600))
        .unwrap();
    drop(handle);

    explainer_artifact::write_preview(dir, &template_document("staging-2")).expect("write second");
    assert!(!young.exists(), "stale staging file must be pruned");
}

#[test]
fn open_target_must_be_the_managed_file_inside_the_preview_directory() {
    let temp = TempDir::new("target");
    let dir = temp.path().join("cache");
    let html = template_document("target");
    let written = explainer_artifact::write_preview(&dir, &html).expect("write preview");
    explainer_artifact::ensure_open_target(&dir, &written.path).expect("managed target accepted");

    // A file in the same directory with an unmanaged name is not a preview.
    let foreign = dir.join("evil.html");
    std::fs::write(&foreign, b"<script>").unwrap();
    assert_eq!(
        explainer_artifact::ensure_open_target(&dir, &foreign).unwrap_err(),
        ArtifactError::Unavailable
    );

    // Neither is a managed-looking name outside the preview directory.
    let outside = temp.path().join(&written.file_name);
    std::fs::write(&outside, &html).unwrap();
    assert_eq!(
        explainer_artifact::ensure_open_target(&dir, &outside).unwrap_err(),
        ArtifactError::Unavailable
    );

    // Nor is a managed name that points somewhere else through a symlink.
    #[cfg(unix)]
    {
        let link = dir.join(format!(
            "{}{}.html",
            ARTIFACT_FILE_PREFIX,
            "b".repeat(DIGEST_HEX_LEN)
        ));
        std::os::unix::fs::symlink(&outside, &link).expect("symlink");
        assert_eq!(
            explainer_artifact::ensure_open_target(&dir, &link).unwrap_err(),
            ArtifactError::Unavailable,
            "symlink escaping the preview directory must be rejected"
        );
    }
}

#[test]
fn error_codes_and_messages_stay_bounded_and_path_free() {
    let errors = [
        ArtifactError::Empty,
        ArtifactError::TooLarge {
            bytes: MAX_ARTIFACT_BYTES + 1,
        },
        ArtifactError::NotGeneratedTemplate,
        ArtifactError::Unavailable,
    ];

    let mut codes = Vec::new();
    for error in errors {
        let code = error.code();
        let message = error.message();
        assert!(code.starts_with("EXPLAINER_"), "unexpected code {code}");
        assert!(code.bytes().all(|byte| byte.is_ascii_uppercase() || byte == b'_'));
        assert!(!message.trim().is_empty());
        assert!(
            message.len() < 160,
            "message must stay short: {} bytes",
            message.len()
        );
        assert!(
            !message.contains('/') && !message.contains('\\'),
            "message must not leak a path: {message}"
        );
        codes.push(code);
    }
    codes.sort_unstable();
    codes.dedup();
    assert_eq!(codes.len(), 4, "error codes must stay distinct");
}

/// The stored document, as the browser will load it.
fn stored_document(dir: &Path, html: &str) -> (PathBuf, String) {
    let written = explainer_artifact::write_preview(dir, html).expect("write preview");
    let document = std::fs::read_to_string(&written.path).expect("read stored document");
    (written.path, document)
}

#[test]
fn stored_document_starts_with_the_shell_csp_meta() {
    let temp = TempDir::new("csp");
    let dir = temp.path();
    let (path, document) = stored_document(dir, &template_document("csp"));

    // Exactly one policy, produced by the shell: the renderer cannot add one
    // (`http-equiv` is not in the attribute table, see explainer_html_guard).
    let policies = document
        .to_ascii_lowercase()
        .matches("content-security-policy")
        .count();
    assert_eq!(policies, 1, "stored document must carry exactly one CSP meta");

    let head = explainer_html::head_open_end(&document).expect("head start tag");
    let first_child = document[head..].trim_start();
    assert!(
        first_child.starts_with(&format!("<{PREVIEW_CSP_META_TAG} content=\"{PREVIEW_CSP}\" />")),
        "CSP meta must be the first element in <head>: {}",
        &first_child[..first_child.len().min(120)]
    );

    // Directives the preview relies on: nothing loads, only the inline stylesheet
    // is permitted, and forms/base-URI tricks are closed.
    for directive in [
        "default-src 'none'",
        "style-src 'unsafe-inline'",
        "form-action 'none'",
        "base-uri 'none'",
    ] {
        assert!(PREVIEW_CSP.contains(directive), "CSP lost {directive}");
        assert!(document.contains(directive), "stored document lost {directive}");
    }
    // No allowance for scripts, remote sources, or any `*`.
    let policy = document
        .split("content=\"")
        .nth(1)
        .and_then(|rest| rest.split('"').next())
        .unwrap_or_default()
        .to_string();
    assert_eq!(policy, PREVIEW_CSP);
    assert!(!policy.contains("script-src"), "scripts must fall back to default-src");
    assert!(!policy.contains('*'), "wildcard source in the preview policy");
    assert!(
        !policy.contains("http") && !policy.contains("unsafe-eval"),
        "remote/eval source in the preview policy"
    );

    // The content-addressed file name matches the bytes on disk.
    assert_eq!(
        path.file_name().unwrap().to_string_lossy(),
        explainer_artifact::artifact_file_name(&document)
    );
}

#[test]
fn the_renderer_document_is_validated_before_the_csp_is_injected() {
    let temp = TempDir::new("csp-order");
    let dir = temp.path();

    // A renderer-supplied policy is still rejected: injection happens exactly
    // once, from the shell.
    let spoofed = template_document("spoof").replace(
        "</head>",
        "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src *\" /></head>",
    );
    assert_eq!(
        explainer_artifact::write_preview(dir, &spoofed).unwrap_err(),
        ArtifactError::NotGeneratedTemplate
    );

    // A document without <head> has nowhere to put the policy: reject it rather
    // than writing an unprotected file.
    assert_eq!(
        explainer_artifact::write_preview(
            dir,
            "<!doctype html><html lang=\"zh-CN\"><body><p>x</p></body></html>"
        )
        .unwrap_err(),
        ArtifactError::NotGeneratedTemplate
    );
    assert!(std::fs::read_dir(dir).expect("dir").next().is_none());
}

#[test]
fn css_resource_references_are_refused_by_the_guard() {
    // Both are resource references that do not spell `url(`; CSP is the runtime
    // boundary, the guard keeps them out of the document entirely.
    let temp = TempDir::new("css-ref");
    let dir = temp.path();
    for css in [
        "<style>p{background-image:image-set(\"https://evil.example/a.png\" 1x)}</style>",
        "<style>@font-face{font-family:x;src:local(\"Arial\")}</style>",
    ] {
        let html = template_document("css").replace("</head>", &format!("{css}</head>"));
        assert_eq!(
            explainer_artifact::write_preview(dir, &html).unwrap_err(),
            ArtifactError::NotGeneratedTemplate,
            "accepted a CSS resource reference: {css}"
        );
    }
}

/// Manual gate: write the real preview document to `ZHIFAN_PREVIEW_PROBE_DIR` so a
/// browser can be pointed at the exact bytes the shell would open (see
/// `docs/EXPLAINER_HTML_EXPORT.md` §6.3). Ignored by default: it writes outside
/// the test temp dirs and is meant to be run explicitly.
#[test]
#[ignore = "manual: writes one preview document for a real-browser CSP probe"]
fn write_probe_document_for_browser_check() {
    let dir = std::env::var("ZHIFAN_PREVIEW_PROBE_DIR")
        .expect("set ZHIFAN_PREVIEW_PROBE_DIR to a directory you own");
    let written = explainer_artifact::write_preview(
        Path::new(&dir),
        include_str!("fixtures/explainer-sample.html"),
    )
    .expect("write probe preview");
    println!("PROBE_DOCUMENT={}", written.path.display());
}
