// Outcome classification for the UI control sweep.
//
// The sweep clicks a lot of controls and cannot judge every result by hand. It
// sorts them into four buckets that a reader can act on, and keeps the raw
// signals next to the bucket so a wrong sort is visible instead of hidden.
//
//   needs-provider     the control only works with a real model/provider
//   error-unreadable   an error surfaced, but it says nothing or contradicts itself
//   layout-suspicious  the result is present but looks broken (overflow/clipped/overlap)
//   no-response        an enabled control did nothing observable at all
//
// Everything here is pure: the browser collects observations, this file decides,
// and the unit tests pin the rules without starting a browser.

export const CATEGORIES = Object.freeze([
  'needs-provider',
  'error-unreadable',
  'layout-suspicious',
  'no-response',
])

/** Alert text short enough, or generic enough, to tell a user nothing. */
const GENERIC_ALERT = [
  /^error$/i,
  /^failed$/i,
  /^失败[。.!！]?$/,
  /^错误[。.!！]?$/,
  /^出错了[。.!！]?$/,
  /^操作失败[。.!！]?$/,
  /^请求失败[。.!！]?$/,
  /^未知错误[。.!！]?$/,
  /^\d{3}$/,
  /^http\s*\d{3}$/i,
]
/** A bare error code is a contract leak, not a message. */
const BARE_CODE = /^[A-Z][A-Z0-9_]{3,}$/
/** The click says it worked. */
const SUCCESS_TEXT = /成功|已保存|已完成|已删除|已提交|已更新|已复制/
/** The click says it did not work. */
const FAILURE_TEXT = /失败|错误|出错|异常|无法|不可用|不能/
/** Wording that can only mean "this needs a model or a provider". */
const PROVIDER_STRONG = /暂不可用|未配置服务商|服务商未配置|请先配置|需要先配置|没有可用的(模型|服务商)|模型不可用|需要模型|需要服务商|provider_not_configured|agent_unavailable|llm_disabled|密钥无效|API\s*Key\s*无效/i

/**
 * True when the text says the click cannot work without a model/provider.
 *
 * Ordinary settings copy says "未配置模型时…" on the About panel; only a phrase
 * that says the action cannot proceed counts, or every settings page would land
 * in this bucket.
 *
 * @param {string} text
 * @returns {boolean}
 */
export function providerUnavailable(text) {
  return PROVIDER_STRONG.test(String(text ?? ''))
}

/**
 * @param {object} observation
 * @param {boolean} observation.enabled control was enabled when clicked
 * @param {boolean} observation.stateChanged DOM/text/ARIA state changed after the click
 * @param {boolean} observation.locationChanged the click navigated
 * @param {string[]} [observation.alerts] `[role=alert]` texts the click added (not page-wide ones)
 * @param {string[]} [observation.consoleErrors] console.error entries since the click
 * @param {string[]} [observation.pageErrors] uncaught exceptions since the click
 * @param {{ method: string, url: string, status: number }[]} [observation.failedResponses]
 * @param {string[]} [observation.added] visible text lines that appeared
 * @param {string[]} [observation.removed] visible text lines that disappeared
 * @param {{ code: string, detail?: string }[]} [observation.layoutIssues]
 * @returns {{ category: string|null, signals: string[] }}
 */
export function classifyOutcome(observation = {}) {
  const alerts = (observation.alerts ?? []).map((text) => String(text ?? '').trim()).filter(Boolean)
  const added = observation.added ?? []
  const removed = observation.removed ?? []
  const consoleErrors = observation.consoleErrors ?? []
  const pageErrors = observation.pageErrors ?? []
  const failed = observation.failedResponses ?? []
  const layoutIssues = observation.layoutIssues ?? []
  const signals = []

  const visibleText = [...alerts, ...added].join('\n')
  // A navigating click shows the destination page, and that page is swept on its
  // own route: attributing its provider notice to the link that opened it would
  // report the same fact once per inbound link.
  if (!observation.locationChanged && providerUnavailable(visibleText)) {
    signals.push('provider-unavailable')
  }

  const genericAlerts = alerts.filter((text) => GENERIC_ALERT.some((pattern) => pattern.test(text)))
  if (genericAlerts.length > 0) signals.push('alert-generic')
  const bareCodes = alerts.filter((text) => BARE_CODE.test(text))
  if (bareCodes.length > 0) signals.push('alert-bare-code')

  const serverFailures = failed.filter((response) => Number(response.status) >= 500)
  if (serverFailures.length > 0 && alerts.length === 0 && added.length === 0) {
    signals.push('silent-5xx')
  }
  if (failed.length > 0 && alerts.some((text) => SUCCESS_TEXT.test(text))) {
    signals.push('alert-contradicts-response')
  }
  if (
    failed.length === 0
    && consoleErrors.length === 0
    && pageErrors.length === 0
    && !providerUnavailable(visibleText)
    && alerts.some((text) => FAILURE_TEXT.test(text))
  ) {
    signals.push('alert-contradicts-response')
  }

  for (const issue of layoutIssues) {
    if (issue?.code) signals.push(`layout-${issue.code}`)
  }

  if (
    observation.enabled !== false
    && !observation.stateChanged
    && !observation.locationChanged
    && alerts.length === 0
    && consoleErrors.length === 0
    && pageErrors.length === 0
    && failed.length === 0
    && added.length === 0
    && removed.length === 0
  ) {
    signals.push('no-visible-change')
  }

  const category = pickCategory(signals)
  return { category, signals }
}

/**
 * One control gets one bucket, by fixed priority.
 *
 * A control can carry several signals; the report keeps all of them, so the
 * bucket only has to be stable and explainable.
 *
 * @param {string[]} signals
 * @returns {string|null}
 */
export function pickCategory(signals) {
  const has = (prefix) => signals.some((signal) => signal === prefix || signal.startsWith(`${prefix}-`))
  if (has('provider-unavailable')) return 'needs-provider'
  if (has('alert-generic') || has('alert-bare-code') || has('silent-5xx') || has('alert-contradicts-response')) {
    return 'error-unreadable'
  }
  if (has('layout')) return 'layout-suspicious'
  if (has('no-visible-change')) return 'no-response'
  return null
}

/**
 * Short human line for one control, used by the markdown report.
 *
 * @param {{ category: string|null, signals: string[] }} outcome
 * @returns {string}
 */
export function describeOutcome({ category, signals } = { category: null, signals: [] }) {
  if (!category) return signals.length > 0 ? signals.join(', ') : 'ok'
  return `${category}: ${signals.join(', ')}`
}
