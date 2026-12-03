// Stable control identity for the UI control sweep.
//
// A sweep is only useful if two runs can be compared. Everything here is a pure
// function of what the page shows, so the same control on the same route gets the
// same id even though the seeded document/thread ids differ between runs.
//
// Identity rules, in order:
//   1. `data-testid` — the app's own contract, so it wins.
//   2. hash(role, accessible name, occurrence index on this route).
// The route in the scope is the de-parameterised route key (`/threads/:threadId`),
// never the live URL: seeded ids change every run.
// A control that only exists after another control was clicked is scoped by that
// opener, so a nested "删除" is not confused with a top-level one.

/** Sentinel for the FNV-1a hash: 32-bit, deterministic, no crypto dependency. */
const FNV_OFFSET = 0x811c9dc5
/** FNV prime. */
const FNV_PRIME = 0x01000193

/**
 * 32-bit FNV-1a as 8 hex characters.
 *
 * Deliberately not `crypto`: the same function runs in the page and in Node, so
 * the browser and the report can agree on a signature without a round trip.
 */
export function fnv1a(text) {
  let hash = FNV_OFFSET >>> 0
  for (let index = 0; index < text.length; index += 1) {
    hash ^= text.charCodeAt(index)
    hash = Math.imul(hash, FNV_PRIME) >>> 0
  }
  return hash.toString(16).padStart(8, '0')
}

/**
 * Normalise an accessible name before hashing.
 *
 * Seeded ids and counters leak into labels ("删除判据文本 2", "thread 8f3a…"), and
 * they change between runs. Stripping them keeps the id on the control rather
 * than on the data.
 */
export function normalizeControlName(value) {
  return String(value ?? '')
    .replace(/\s+/g, ' ')
    .replace(/[0-9a-f]{8,}/gi, ':id')
    .replace(/\b\d{4,}\b/g, ':n')
    .trim()
    .slice(0, 80)
}

/**
 * Identity of one control.
 *
 * @param {object} control
 * @param {string} control.routeKey de-parameterised route, e.g. `/threads/:threadId`
 * @param {string} [control.opener] identity base of the control that opened this one
 * @param {string|null} [control.testId]
 * @param {string} control.role
 * @param {string} control.name accessible name (raw; normalised here)
 * @param {number} [control.index] occurrence of this role+name pair on the page
 * @returns {{ id: string, source: 'data-testid' | 'role-name-path-index', base: string }}
 */
export function controlId({ routeKey, opener = null, testId = null, role = '', name = '', index = 0 }) {
  const scope = opener ? `${routeKey}~${opener}` : routeKey
  const trimmedTestId = typeof testId === 'string' ? testId.trim() : ''
  if (trimmedTestId) {
    const base = `testid:${trimmedTestId}`
    return { id: `${scope}#${base}`, source: 'data-testid', base }
  }
  const base = fnv1a([role, normalizeControlName(name), String(index)].join('\u0000'))
  return { id: `${scope}#${base}`, source: 'role-name-path-index', base }
}

/**
 * Controls the sweep must not click, and why.
 *
 * The list is deliberately narrow. Deletes are allowed because the data root is
 * throwaway; these are the clicks whose effect leaves the isolated environment or
 * needs a model. Returning the reason (not just `true`) is what lets the report
 * say `skipped-guarded` with an explanation a reviewer can accept.
 *
 * @param {{ tag?: string, type?: string, testId?: string, name?: string }} control
 * @returns {{ code: string, reason: string } | null}
 */
export function guardReason({ tag = '', type = '', testId = '', name = '' } = {}) {
  const tagName = String(tag).toLowerCase()
  const inputType = String(type).toLowerCase()
  if ((tagName === 'input' && inputType === 'file') || /file-input|file-upload/.test(String(testId))) {
    return { code: 'file-dialog', reason: 'opens a system file dialog' }
  }
  if (/选择文件|选择要导入|打开文件选择|导入资料|上传资料|choose file|browse file/i.test(String(name))) {
    return { code: 'file-dialog', reason: 'opens a system file dialog' }
  }
  // A text field has no click outcome to observe: clicking it focuses, it does
  // not change the page. Treating it as a click target reported every input as
  // `no-response` (4 of 14 in the first full run).
  const clickableInputTypes = new Set(['checkbox', 'radio', 'button', 'submit', 'reset', 'range', 'color'])
  if ((tagName === 'input' && !clickableInputTypes.has(inputType)) || tagName === 'textarea') {
    return { code: 'text-input', reason: 'a text field is typed into, it has no click outcome' }
  }
  const text = `${name} ${testId}`
  // A link that navigates is not a write. Only a link that clearly downloads,
  // exports, quits or uninstalls keeps a guard; otherwise a section link named
  // "数据与备份" would hide the whole section from the sweep.
  if (tagName === 'a' && !/导出|下载|export|download|卸载|退出/i.test(text)) return null
  const guards = [
    { code: 'export', pattern: /导出|export|下载到|保存到本地|save-to-file/i, reason: 'writes a file outside the isolated data root' },
    { code: 'restore', pattern: /恢复|还原|restore/i, reason: 'backup restore replaces data' },
    { code: 'backup', pattern: /备份|backup|快照/i, reason: 'backup write path touches the user data root' },
    { code: 'quit', pattern: /退出|quit|关闭应用|close-app/i, reason: 'quits the application' },
    { code: 'tray', pattern: /托盘|tray|最小化到/i, reason: 'tray / window-manager control' },
    { code: 'uninstall', pattern: /卸载|uninstall/i, reason: 'uninstall' },
    { code: 'system-dir', pattern: /打开目录|打开文件夹|打开日志|文件管理器|数据目录|reveal-in/i, reason: 'opens the host file manager' },
    {
      code: 'model-generation',
      pattern: /生成讲解|重新生成|生成练习|生成题目|生成题|AI ?讲解|AI ?解读|生成总结|生成卡片|模型生成|调用模型/i,
      reason: 'needs a real model provider',
    },
  ]
  for (const guard of guards) {
    if (guard.pattern.test(text)) return { code: guard.code, reason: guard.reason }
  }
  return null
}
