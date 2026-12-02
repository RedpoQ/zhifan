/**
 * User-level actions and the assertions built on them.
 *
 * Every helper here performs something a person can do in the window: click a
 * labelled control, type into a field, drop a file into the file input, go back.
 * Reads are confined to what the screen shows and to the app's public transport.
 * Nothing sets React state or writes the database; a check that cannot be
 * satisfied that way is a failure, not a workaround.
 */

import { ELEMENT_KEY, uiSnapshot, waitFor } from './w3c.mjs'

export class CheckFailure extends Error {
  constructor(message) {
    super(message)
    this.name = 'CheckFailure'
  }
}

/** Recorded check: the evidence keeps both the claim and the observed value. */
export function makeChecker(evidence) {
  const results = []
  const check = (name, condition, detail = '') => {
    const pass = Boolean(condition)
    results.push({ name, pass, detail })
    if (!pass) throw new CheckFailure(`${name}: ${detail}`)
    return true
  }
  return { check, results }
}

/**
 * Rendered text of one element.
 *
 * WebKitGTK's `GET /element/{id}/text` answers with an empty string for some
 * nested headings, so the DOM `innerText` is the reliable read. Reading it does
 * not change state; the click that caused it already happened.
 */
export async function textOf(session, elementId) {
  return session.executeSync(
    'const el = arguments[0]; return el ? (el.innerText || "").trim() : "";',
    [{ [ELEMENT_KEY]: elementId }],
  )
}

/**
 * Click the control whose visible text matches. `selector` narrows the search
 * (a tab, a button inside one card) so two identical labels stay distinguishable.
 */
export async function clickByText(session, text, { selector = 'button, a, [role="tab"], [role="button"]', exact = true } = {}) {
  const elements = await session.findElements(selector)
  for (const element of elements) {
    const label = await textOf(session, element)
    const matched = exact ? label === text : label.includes(text)
    if (matched) {
      await session.click(element)
      return label
    }
  }
  throw new CheckFailure(`no ${selector} with text "${text}" (tried ${elements.length} candidates)`)
}

export async function clickByLabel(session, label) {
  const element = await session.findElement(`[aria-label="${label}"]`)
  await session.click(element)
  return element
}

export async function waitForSelector(session, css, { timeoutMs = 15000, label = css } = {}) {
  return waitFor(async () => {
    const elements = await session.findElements(css)
    return elements[0]
  }, { timeoutMs, label: `element ${label}` })
}

export async function waitForText(session, text, { timeoutMs = 15000 } = {}) {
  return waitFor(async () => {
    const snapshot = await uiSnapshot(session)
    const hit = snapshot.lines.find((line) => line.includes(text))
    return hit ?? null
  }, { timeoutMs, label: `visible text "${text}"` })
}

export async function waitForUrl(session, fragment, { timeoutMs = 20000 } = {}) {
  return waitFor(async () => {
    const url = await session.getUrl()
    return url.includes(fragment) ? url : null
  }, { timeoutMs, label: `url containing ${fragment}` })
}

/** Type the way a person does: clear what is there, then send the characters. */
export async function fillField(session, css, value) {
  const element = await session.findElement(css)
  await session.clear(element)
  await session.sendKeys(element, value)
  return element
}

export async function fieldValue(session, css) {
  const element = await session.findElement(css)
  return session.property(element, 'value')
}

/** Attach a file to a real `<input type="file">`, as the file picker would. */
export async function uploadFile(session, css, filePath) {
  const element = await session.findElement(css)
  await session.sendKeys(element, filePath)
}

/** Is `text` visible somewhere in the window right now? */
export async function seesText(session, text) {
  const snapshot = await uiSnapshot(session)
  return snapshot.lines.some((line) => line.includes(text))
}

/**
 * Restart the app: destroy the session (the driver closes the app) and open a
 * new one on the same run directory. Same binary, same data root, new process —
 * this is the desktop twin of the browser skill's "backend restart" step.
 */
export async function restartApp({ session, port, runDir, createAppSession }) {
  await session.delete()
  await new Promise((resolve) => setTimeout(resolve, 1500))
  return createAppSession({ port, runDir })
}
