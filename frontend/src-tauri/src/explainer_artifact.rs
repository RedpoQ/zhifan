//! App-owned, content-addressed HTML preview artifact for the default browser.
//!
//! ## Why this module exists
//!
//! 「学习线程图解」的导出 HTML 是前端模板的确定性输出：`buildStudyThreadExplainerHtml`
//! 把整份文档写死成一个模板，所有插值字段都先过 `escapeHtml`（`& < > " '` 全转义），
//! 模板里没有 `<script>`、没有远程资源。桌面端要把它交给系统默认浏览器查看，但**不能**
//! 因此把「打开任意路径 / 任意 URL / 通用 shell」暴露给渲染进程：那是能启动任意本地
//! 程序、能触发系统协议处理器的边界，一旦渲染进程被注入就是持久化执行面。
//!
//! 这里的契约三条同时成立：
//!
//! * **调用方只给 HTML 文本**。命令参数里没有路径、没有 URL、没有文件名。文件名由内容
//!   摘要决定（`zhifan-explainer-<sha256 前 32 hex>.html`），所以目标路径既不可能被
//!   操作者指定，也不可能靠 `..`/绝对路径穿越出目录。
//! * **落盘位置由应用决定**。只用 `app_cache_dir()/explainer-preview`，不碰用户文档目录、
//!   不碰业务数据根、不碰可执行文件目录，也不产生需要迁移的持久事实。
//! * **有界**。单文件 4 MiB 上限；目录里只保留最近 8 个受管文件，且只删除本模块自己的
//!   命名模式（前缀 + 32 hex + `.html`），目录里其它文件一律不动。
//!
//! 文档的标签 / 属性 / 样式 / 实体由 [`crate::explainer_html`] 做静态白名单校验：只避开
//! 几个关键词不是边界（内联处理器、远程资源、`<meta refresh>`、CSS `url()` 都能绕过黑名单）。
//!
//! 打开动作发生在二次校验之后（[`ensure_open_target`]）：把待打开路径与目录同时
//! canonicalize，要求父目录一致、文件名匹配受管模式——即使缓存目录里被塞进符号链接或
//! 手工文件，也不会被当成预览目标交出去。
//!
//! ## 为什么不做成「通用打开器」
//!
//! `tauri-plugin-shell` 的 JS 侧 `open` 需要 capabilities 授权通用 URL/路径 scope，
//! 而这里只需要「我自己刚生成的那一个文件」。所以命令不给渲染进程任何目标参数，
//! 也不新增 capability：命令本身只做「写入 → 校验 → 用壳里既有的 open 打开」。
//! 详见 `docs/EXPLAINER_HTML_EXPORT.md`。

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, SystemTime};

use sha2::{Digest, Sha256};

use crate::explainer_html;

/// Cache sub-directory owned by this module (`app_cache_dir()/explainer-preview`).
pub(crate) const ARTIFACT_DIR_NAME: &str = "explainer-preview";
/// Every managed file name starts with this prefix.
pub(crate) const ARTIFACT_FILE_PREFIX: &str = "zhifan-explainer-";
/// Every managed file name ends with this suffix.
pub(crate) const ARTIFACT_FILE_SUFFIX: &str = ".html";
/// Hex width of the content digest embedded in a managed file name (128 bits).
pub(crate) const DIGEST_HEX_LEN: usize = 32;
/// Hard cap for one generated document (bytes of UTF-8 HTML).
pub(crate) const MAX_ARTIFACT_BYTES: usize = 4 * 1024 * 1024;
/// Managed files kept on disk; older previews are pruned after each write.
pub(crate) const MAX_RETAINED_ARTIFACTS: usize = 8;
/// Staged writes younger than this may belong to a concurrent command invocation.
pub(crate) const STAGING_GRACE: Duration = Duration::from_secs(600);

/// Content policy of the written preview document, injected by the shell and
/// never supplied by the renderer.
///
/// The artifact is opened by the **user's real browser** over `file://`, where the
/// app WebView CSP does not apply, and structural validation alone cannot stop a
/// resource reference (CSS `image-set("https://…" 1x)`, `src:` descriptors, a
/// future attribute). This meta is the boundary that actually blocks the request
/// and any script: everything falls back to `default-src 'none'`, and only the
/// template's inline `<style>` block is allowed.
pub(crate) const PREVIEW_CSP: &str =
    "default-src 'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'";

/// Injected element; it is the first child of `<head>` by construction.
pub(crate) const PREVIEW_CSP_META_TAG: &str = "meta http-equiv=\"Content-Security-Policy\"";

/// Why a preview could not be produced. Codes are stable; messages are bounded
/// user-facing text that never contains a path, URL or raw error.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum ArtifactError {
    /// The renderer sent an empty document.
    Empty,
    /// The document exceeds [`MAX_ARTIFACT_BYTES`].
    TooLarge { bytes: usize },
    /// The document is not the app's own escaped template output.
    NotGeneratedTemplate,
    /// The cache directory or the default browser is unavailable.
    Unavailable,
}

impl ArtifactError {
    pub(crate) fn code(self) -> &'static str {
        match self {
            ArtifactError::Empty => "EXPLAINER_HTML_EMPTY",
            ArtifactError::TooLarge { .. } => "EXPLAINER_HTML_TOO_LARGE",
            ArtifactError::NotGeneratedTemplate => "EXPLAINER_HTML_NOT_GENERATED",
            ArtifactError::Unavailable => "EXPLAINER_PREVIEW_UNAVAILABLE",
        }
    }

    pub(crate) fn message(self) -> String {
        match self {
            ArtifactError::Empty => "生成的图解 HTML 是空的，没有可预览的内容。".to_string(),
            ArtifactError::TooLarge { .. } => format!(
                "生成的图解 HTML 超过 {} MiB 上限，已停止预览。",
                MAX_ARTIFACT_BYTES / (1024 * 1024)
            ),
            ArtifactError::NotGeneratedTemplate => {
                "只允许预览由应用模板生成的图解 HTML。".to_string()
            }
            ArtifactError::Unavailable => "无法在默认浏览器中打开图解预览。".to_string(),
        }
    }
}

/// Result of a successful staged write.
#[derive(Debug)]
pub(crate) struct ArtifactWrite {
    /// Managed, content-addressed file name (never caller-supplied).
    pub(crate) file_name: String,
    /// Absolute path inside the app cache directory.
    pub(crate) path: PathBuf,
    /// Document size in bytes.
    pub(crate) bytes: usize,
}

/// Content-addressed file name for one stored document.
///
pub(crate) fn artifact_file_name(document: &str) -> String {
    format!(
        "{}{}{}",
        ARTIFACT_FILE_PREFIX,
        content_digest(document),
        ARTIFACT_FILE_SUFFIX
    )
}

/// First [`DIGEST_HEX_LEN`] hex characters of the document's SHA-256.
pub(crate) fn content_digest(html: &str) -> String {
    let digest = Sha256::digest(html.as_bytes());
    let mut out = String::with_capacity(DIGEST_HEX_LEN);
    for byte in digest {
        for nibble in [byte >> 4, byte & 0x0f] {
            if out.len() >= DIGEST_HEX_LEN {
                return out;
            }
            out.push(char::from_digit(u32::from(nibble), 16).unwrap_or('0'));
        }
    }
    out
}

/// `true` for names this module owns: prefix + 32 lowercase hex + `.html`.
pub(crate) fn is_managed_file_name(name: &str) -> bool {
    let Some(rest) = name.strip_prefix(ARTIFACT_FILE_PREFIX) else {
        return false;
    };
    let Some(digest) = rest.strip_suffix(ARTIFACT_FILE_SUFFIX) else {
        return false;
    };
    digest.len() == DIGEST_HEX_LEN
        && digest
            .bytes()
            .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

/// `true` for staging files this module owns: `.<managed>.<pid>-<seq>.tmp`.
fn is_managed_staging_name(name: &str) -> bool {
    let Some(rest) = name.strip_prefix('.') else {
        return false;
    };
    let Some(rest) = rest.strip_suffix(".tmp") else {
        return false;
    };
    let Some((managed, stamp)) = rest.rsplit_once('.') else {
        return false;
    };
    is_managed_file_name(managed)
        && !stamp.is_empty()
        && stamp
            .bytes()
            .all(|byte| byte.is_ascii_digit() || byte == b'-')
}

/// Per-process staging suffix; a counter keeps concurrent invocations apart so
/// two identical requests never stage over each other.
fn next_staging_name(file_name: &str) -> String {
    static STAGING_SEQ: AtomicU64 = AtomicU64::new(0);
    let seq = STAGING_SEQ.fetch_add(1, Ordering::Relaxed);
    format!(".{}.{}-{}.tmp", file_name, std::process::id(), seq)
}

/// Insert the fixed CSP meta as the first child of `<head>`.
///
/// The renderer cannot produce `http-equiv` (the attribute table has no such
/// entry), so the stored document contains exactly this one policy.
fn with_preview_csp(html: &str) -> Result<String, ArtifactError> {
    let insert_at = explainer_html::head_open_end(html).ok_or(ArtifactError::NotGeneratedTemplate)?;
    let mut document = String::with_capacity(html.len() + PREVIEW_CSP.len() + 64);
    document.push_str(&html[..insert_at]);
    document.push_str("\n  <");
    document.push_str(PREVIEW_CSP_META_TAG);
    document.push_str(" content=\"");
    document.push_str(PREVIEW_CSP);
    document.push_str("\" />");
    document.push_str(&html[insert_at..]);
    Ok(document)
}

/// Validate, then write one preview into `dir`.
///
/// Order matches the repository's cross-resource rule: stage under a private
/// temp name, rename into place atomically, then prune. Nothing is rewritten
/// when a file with the same content-addressed name already has the same length
/// (the preview is idempotent across repeat clicks).
///
/// What reaches the disk is [`with_preview_csp`] of the validated input, and the
/// content-addressed name is derived from **that** document, so the file name
/// always matches the bytes on disk.
pub(crate) fn write_preview(dir: &Path, html: &str) -> Result<ArtifactWrite, ArtifactError> {
    if html.is_empty() {
        return Err(ArtifactError::Empty);
    }
    if html.len() > MAX_ARTIFACT_BYTES {
        return Err(ArtifactError::TooLarge { bytes: html.len() });
    }
    explainer_html::validate(html).map_err(|_| ArtifactError::NotGeneratedTemplate)?;

    let document = with_preview_csp(html)?;
    let bytes = document.len();
    if bytes > MAX_ARTIFACT_BYTES {
        return Err(ArtifactError::TooLarge { bytes });
    }

    std::fs::create_dir_all(dir).map_err(|_| ArtifactError::Unavailable)?;

    let file_name = artifact_file_name(&document);
    if !is_managed_file_name(&file_name) {
        return Err(ArtifactError::Unavailable);
    }
    let path = dir.join(&file_name);

    let reused = std::fs::metadata(&path)
        .map(|meta| meta.is_file() && meta.len() == bytes as u64)
        .unwrap_or(false);
    if !reused {
        let staging = dir.join(next_staging_name(&file_name));
        let staged = std::fs::write(&staging, document.as_bytes())
            .and_then(|_| std::fs::rename(&staging, &path));
        if staged.is_err() {
            let _ = std::fs::remove_file(&staging);
            return Err(ArtifactError::Unavailable);
        }
    }

    prune(dir, &file_name);
    Ok(ArtifactWrite {
        file_name,
        path,
        bytes,
    })
}

/// Defence in depth before the OS is asked to open anything: the target must
/// still be a managed file directly inside `dir` (symlinks resolved).
pub(crate) fn ensure_open_target(dir: &Path, path: &Path) -> Result<(), ArtifactError> {
    let file_name = path.file_name().and_then(|name| name.to_str());
    let Some(file_name) = file_name else {
        return Err(ArtifactError::Unavailable);
    };
    if !is_managed_file_name(file_name) {
        return Err(ArtifactError::Unavailable);
    }
    let canonical_dir = std::fs::canonicalize(dir).map_err(|_| ArtifactError::Unavailable)?;
    let canonical_path = std::fs::canonicalize(path).map_err(|_| ArtifactError::Unavailable)?;
    if canonical_path.parent() != Some(canonical_dir.as_path()) {
        return Err(ArtifactError::Unavailable);
    }
    if canonical_path.file_name() != Some(std::ffi::OsStr::new(file_name)) {
        return Err(ArtifactError::Unavailable);
    }
    Ok(())
}

/// Keep at most [`MAX_RETAINED_ARTIFACTS`] managed files, newest first.
///
/// Best-effort: an unreadable entry or a failed removal never fails the preview.
/// Only `is_managed_file_name` entries are candidates, so unrelated files and
/// directories in the cache are never touched.
fn prune(dir: &Path, keep: &str) {
    let Ok(entries) = std::fs::read_dir(dir) else {
        return;
    };
    let now = SystemTime::now();
    let mut managed: Vec<(SystemTime, String)> = Vec::new();
    let mut staging: Vec<(SystemTime, PathBuf)> = Vec::new();

    for entry in entries.flatten() {
        let name = entry.file_name().to_string_lossy().to_string();
        let Ok(meta) = entry.metadata() else {
            continue;
        };
        let modified = meta.modified().unwrap_or(SystemTime::UNIX_EPOCH);
        if meta.is_file() && is_managed_file_name(&name) {
            managed.push((modified, name));
        } else if meta.is_file() && is_managed_staging_name(&name) {
            staging.push((modified, entry.path()));
        }
    }

    // Newest first; the name breaks ties deterministically.
    managed.sort_by(|left, right| right.0.cmp(&left.0).then_with(|| right.1.cmp(&left.1)));
    let mut kept = 0usize;
    for (_, name) in managed {
        if name == keep {
            kept += 1;
            continue;
        }
        if kept < MAX_RETAINED_ARTIFACTS {
            kept += 1;
            continue;
        }
        let _ = std::fs::remove_file(dir.join(name));
    }

    // Orphaned staging files from a crashed run. Anything young enough to belong
    // to a concurrent invocation is left alone.
    for (modified, path) in staging {
        let expired = now
            .duration_since(modified)
            .map(|age| age > STAGING_GRACE)
            .unwrap_or(false);
        if expired {
            let _ = std::fs::remove_file(path);
        }
    }
}
