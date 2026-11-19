/**
 * One entry point for showing a generated explainer HTML document to the user.
 *
 * ## Why this module exists
 *
 * 「学习线程图解」的 HTML 由前端模板确定性生成（`buildStudyThreadExplainerHtml`：
 * 整份文档是一个模板，所有插值字段先 `escapeHtml`，没有 `<script>`、没有远程资源）。
 * 同一个文档要落到两个不同的「交付面」：
 *
 * * **桌面（Tauri）**：交给 Rust 写进应用缓存并调用系统默认浏览器。渲染进程不提供
 *   任何路径/URL/文件名参数，见 `desktop-api.ts::openGeneratedHtmlPreview` 与
 *   `src-tauri/src/explainer_artifact.rs`。
 * * **浏览器（`npm run dev` / 网页构建）**：没有壳、没有应用缓存，退化为本地下载
 *   `Blob`，用户自己决定存放位置。这条退路也保证桌面端 `open` 失败时用户仍有出口。
 *
 * 页面不应该自己判断 `isTauri`：两条交付面的选择（以及文件名清洗）只在这里判定一次，
 * 页面只拿到结果用于提示文案。
 *
 * ## 已知边界
 *
 * - 这里不生成 HTML，也不做转义：模板是唯一生成者，本模块只负责交付。
 * - 桌面端不保存「独立 HTML artifact」这一持久事实（决策见
 *   `docs/EXPLAINER_HTML_EXPORT.md`）：缓存文件是投影，内容定址、有界保留、可随时重建。
 */

import {
  MAX_GENERATED_HTML_BYTES,
  GeneratedHtmlPreviewFailure,
  canOpenGeneratedHtmlPreview,
  openGeneratedHtmlPreview,
} from './desktop-api'

/** Fallback base name when a thread has no usable title. */
const FALLBACK_BASE_NAME = 'study-thread'

/** Longest base name kept in a download file name (before the suffix). */
const MAX_BASE_NAME_LENGTH = 80

export interface ExplainerExportRequest {
  /** Self-contained HTML produced by the frontend template (already escaped). */
  html: string
  /** Thread title, used only for the browser download file name. */
  title?: string | null
}

export type ExplainerExportOutcome =
  /** Desktop: the shell wrote the cached preview and asked the OS to open it. */
  | { surface: 'browser'; fileName: string; bytes: number }
  /** Browser: a local download was triggered. */
  | { surface: 'download'; fileName: string }

/**
 * Sanitized download file name: letters/digits/`_`/`-` only, bounded length.
 *
 * Desktop previews ignore this name entirely (Rust derives a content-addressed
 * one), so this is purely a user-facing download convenience.
 */
export function explainerDownloadFileName(title?: string | null): string {
  const base = (title ?? '')
    .trim()
    .replace(/[^\p{L}\p{N}_-]+/gu, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, MAX_BASE_NAME_LENGTH)
  return `${base || FALLBACK_BASE_NAME}-explainer.html`
}

/**
 * Hand a generated explainer document to the user.
 *
 * Throws {@link GeneratedHtmlPreviewFailure} for the two cases that can be
 * decided before touching any surface (empty / obviously oversized document).
 * Desktop failures from the shell (path, template tripwire, no browser) surface
 * as the same error type, so a caller can either retry, fall back to
 * `downloadExplainerHtml`, or show the message.
 */
export async function exportExplainerHtml(
  request: ExplainerExportRequest,
): Promise<ExplainerExportOutcome> {
  const { html, title } = request

  if (html.length === 0) {
    throw new GeneratedHtmlPreviewFailure('EXPLAINER_HTML_EMPTY', '生成的图解 HTML 是空的。')
  }
  // Cheap pre-check only: UTF-16 length is a lower bound on the UTF-8 byte size,
  // so this never rejects anything Rust would accept, and Rust still enforces the
  // real byte cap (a rejected document comes back as EXPLAINER_HTML_TOO_LARGE).
  if (html.length > MAX_GENERATED_HTML_BYTES) {
    throw new GeneratedHtmlPreviewFailure(
      'EXPLAINER_HTML_TOO_LARGE',
      `生成的图解 HTML 超过 ${MAX_GENERATED_HTML_BYTES / (1024 * 1024)} MiB 上限，已停止预览。`,
    )
  }

  if (canOpenGeneratedHtmlPreview()) {
    const opened = await openGeneratedHtmlPreview(html)
    return { surface: 'browser', fileName: opened.fileName, bytes: opened.bytes }
  }

  const fileName = explainerDownloadFileName(title)
  downloadExplainerHtml(html, fileName)
  return { surface: 'download', fileName }
}

/**
 * Trigger a local download of the generated document (browser build only).
 *
 * Exported so the desktop path can be retried as a download when the shell has
 * no default browser or the OS hand-off fails.
 */
export function downloadExplainerHtml(html: string, fileName: string): void {
  const blob = new Blob([html], { type: 'text/html;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = fileName
  link.rel = 'noopener'
  document.body.appendChild(link)
  link.click()
  link.remove()
  // The revoke is deliberately deferred: WebKit (the desktop WebView on macOS)
  // aborts a download whose object URL is revoked in the same task.
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
