/**
 * Minimal W3C WebDriver client for the 知返 desktop WebView.
 *
 * The desktop app is driven through WebKitWebDriver on Linux, which speaks the
 * W3C protocol over HTTP. Windows has no usable equivalent: msedgedriver needs a
 * WebView2 DevTools port that the runtime does not open (see
 * docs/DESKTOP_VERIFICATION.md §3.1; the Windows lane in lib/cua.mjs reads UIA
 * instead). Adding WebdriverIO would
 * mean a new dependency for four verbs, so this file speaks the protocol
 * directly: one fetch call per command, no retries hidden inside the client.
 *
 * Deliberate limits: every helper fails loudly with the driver's own error text.
 * A helper that silently re-finds an element hides a real re-render bug.
 */

export const ELEMENT_KEY = 'element-6066-11e4-a52e-4f735466cecf'

export class WebDriverError extends Error {
  constructor(message, { status, code, body } = {}) {
    super(message)
    this.name = 'WebDriverError'
    this.httpStatus = status
    this.code = code
    this.body = body
  }
}

export class WebDriverSession {
  constructor({ port, host = '127.0.0.1', sessionId }) {
    this.base = `http://${host}:${port}`
    this.sessionId = sessionId
  }

  static async create({ port, host = '127.0.0.1', binary, args = [], capabilities = {} }) {
    const body = {
      capabilities: {
        alwaysMatch: {
          'webkitgtk:browserOptions': { binary, args },
          ...capabilities,
        },
      },
    }
    const payload = await request('POST', `http://${host}:${port}/session`, body)
    return new WebDriverSession({ port, host, sessionId: payload.sessionId })
  }

  get url_() {
    return `${this.base}/session/${this.sessionId}`
  }

  async command(method, suffix, body) {
    return request(method, `${this.url_}${suffix}`, body)
  }

  async delete() {
    await this.command('DELETE', '')
  }

  async getUrl() {
    return this.command('GET', '/url')
  }

  async navigate(url) {
    await this.command('POST', '/url', { url })
  }

  /** Browser history back: the same action as Alt+Left in the app window. */
  async back() {
    await this.command('POST', '/back', {})
  }

  async refresh() {
    await this.command('POST', '/refresh', {})
  }

  /** @returns {Promise<string>} element id */
  async findElement(cssSelector) {
    const value = await this.command('POST', '/element', {
      using: 'css selector',
      value: cssSelector,
    })
    return value[ELEMENT_KEY]
  }

  async findElements(cssSelector) {
    const value = await this.command('POST', '/elements', {
      using: 'css selector',
      value: cssSelector,
    })
    return value.map((element) => element[ELEMENT_KEY])
  }

  async click(elementId) {
    await this.command('POST', `/element/${elementId}/click`, {})
  }

  async clear(elementId) {
    await this.command('POST', `/element/${elementId}/clear`, {})
  }

  async sendKeys(elementId, text) {
    await this.command('POST', `/element/${elementId}/value`, {
      text: String(text),
      value: [...String(text)],
    })
  }

  async text(elementId) {
    return this.command('GET', `/element/${elementId}/text`)
  }

  async attribute(elementId, name) {
    return this.command('GET', `/element/${elementId}/attribute/${encodeURIComponent(name)}`)
  }

  /** Same command as {@link attribute}; reads better at call sites that name an attribute. */
  async getAttribute(elementId, name) {
    return this.attribute(elementId, name)
  }

  async property(elementId, name) {
    return this.command('GET', `/element/${elementId}/property/${encodeURIComponent(name)}`)
  }

  async displayed(elementId) {
    return this.command('GET', `/element/${elementId}/displayed`)
  }

  async elementRect(elementId) {
    return this.command('GET', `/element/${elementId}/rect`)
  }

  /** Standard script semantics: the script is wrapped in an async function. */
  async execute(script, args = []) {
    return this.command('POST', '/execute/async', { script, args })
  }

  async executeSync(script, args = []) {
    return this.command('POST', '/execute/sync', { script, args })
  }

  async screenshot() {
    return this.command('GET', '/screenshot')
  }

  async source() {
    return this.command('GET', '/source')
  }

  async getWindowRect() {
    return this.command('GET', '/window/rect')
  }

  async setWindowRect({ width, height }) {
    return this.command('POST', '/window/rect', { width, height })
  }

  async isAlive() {
    try {
      await this.getUrl()
      return true
    } catch {
      return false
    }
  }
}

async function request(method, url, body) {
  const init = { method, headers: { 'Content-Type': 'application/json' } }
  if (body !== undefined) init.body = JSON.stringify(body)

  let response
  try {
    response = await fetch(url, init)
  } catch (error) {
    throw new WebDriverError(`${method} ${url} failed: ${error.message}`, {
      body: String(error.cause ?? ''),
    })
  }

  const text = await response.text()
  let payload = null
  if (text) {
    try {
      payload = JSON.parse(text)
    } catch {
      throw new WebDriverError(`${method} ${url} returned non-JSON body`, {
        status: response.status,
        body: text.slice(0, 500),
      })
    }
  }

  if (!response.ok || (payload && payload.value && payload.value.error)) {
    const value = payload?.value ?? {}
    throw new WebDriverError(
      `${method} ${url} -> ${response.status} ${value.error ?? 'unknown'}: ${value.message ?? ''}`,
      { status: response.status, code: value.error, body: text.slice(0, 800) },
    )
  }

  return payload?.value
}

/**
 * Poll `probe` until it returns a truthy value. `probe` throwing is a normal
 * "not yet" answer (the element does not exist, the text is not there yet).
 * The timeout is the point: a missing state must fail as a missing state.
 */
export async function waitFor(probe, { timeoutMs = 15000, intervalMs = 150, label = 'condition' } = {}) {
  const started = Date.now()
  let lastError = null
  while (Date.now() - started < timeoutMs) {
    try {
      const value = await probe()
      if (value) return value
    } catch (error) {
      lastError = error
    }
    await new Promise((resolve) => setTimeout(resolve, intervalMs))
  }
  const reason = lastError ? ` (last error: ${lastError.message})` : ''
  throw new Error(`timed out after ${timeoutMs}ms waiting for ${label}${reason}`)
}

/**
 * Read-only app-state facts through the app's own desktop transport.
 *
 * With `withGlobalTauri` the WebView exposes the same `ipc_send` command the
 * production React code calls, so a `GET` here reaches the real FastAPI app over
 * the real Rust↔Python frame protocol. That makes it the desktop equivalent of
 * the browser driver's public-API reads: facts, not a second write path.
 */
export const READ_API = `
  const done = arguments[arguments.length - 1];
  const [method, path, query] = arguments;
  (async () => {
    const id = 'verify-' + Math.random().toString(36).slice(2);
    const result = await window.__TAURI__.core.invoke('ipc_send', {
      id,
      request: { method, path, query: query || undefined },
    });
    let body = result.body;
    if (result.encoding === 'base64') body = atob(body);
    let json = null;
    try { json = JSON.parse(body); } catch (e) { json = null; }
    done({ status: result.status, contentType: result.contentType, body, json });
  })().catch((error) => done({ error: String(error && error.message ? error.message : error) }));
`

export async function apiGet(session, path, query) {
  const result = await session.execute(READ_API, ['GET', path, query ?? null])
  if (!result || result.error) {
    throw new Error(`ipc GET ${path} failed: ${result?.error ?? 'no result'}`)
  }
  return result
}

/**
 * A compact, stable description of what a user can see and act on. Used as the
 * text twin of a screenshot; it is not an accessibility audit.
 */
export const UI_SNAPSHOT_SCRIPT = `
  const done = arguments[arguments.length - 1];
  const describe = (element) => {
    const parts = [];
    const role = element.getAttribute('role') || element.tagName.toLowerCase();
    const name =
      element.getAttribute('aria-label') ||
      element.getAttribute('data-testid') ||
      (element.labels && element.labels[0] && element.labels[0].textContent) ||
      element.getAttribute('placeholder') ||
      element.getAttribute('title') ||
      '';
    parts.push(role);
    if (name) parts.push(JSON.stringify(name.trim().slice(0, 80)));
    for (const attribute of ['data-unit-list-status', 'data-testid', 'data-objective-version-id', 'aria-selected', 'aria-expanded', 'aria-disabled', 'disabled', 'type']) {
      const value = element.getAttribute(attribute);
      if (value !== null && value !== '' && attribute !== 'data-testid') parts.push(attribute + '=' + value);
    }
    const text = (element.innerText || '').trim().replace(/\\s+/g, ' ');
    const interactive = ['A', 'BUTTON', 'TAB', 'INPUT', 'TEXTAREA', 'SELECT'].includes(element.tagName) || element.getAttribute('role');
    if (text && (interactive || !element.children.length)) parts.push('text=' + JSON.stringify(text.slice(0, 140)));
    return parts.join(' ');
  };
  const nodes = [...document.querySelectorAll('button, a, input, textarea, select, [role], h1, h2, h3, [data-testid]')];
  const lines = nodes
    .filter((element) => {
      const rect = element.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    })
    .map((element) => describe(element));
  done({ url: location.href, title: document.title, lines });
`

export async function uiSnapshot(session) {
  return session.execute(UI_SNAPSHOT_SCRIPT, [])
}
