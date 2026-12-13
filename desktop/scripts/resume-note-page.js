// Evaluated through the isolated MyGo page session. Only public DOM interactions;
// no application store, IPC, HTTP, backend seeding or router shortcuts.
async function resumeNotePage(step, fixture) {
  const el = (selector) => document.querySelector(selector)
  const visible = (node) => node && node.getClientRects().length > 0 && getComputedStyle(node).visibility !== 'hidden'
  async function wait(label, read) {
    const deadline = performance.now() + 15_000
    while (performance.now() < deadline) {
      const value = read()
      if (value) return value
      await new Promise((resolve) => setTimeout(resolve, 100))
    }
    const alert = [...document.querySelectorAll('[role=alert]')].filter(visible).map((a) => a.innerText).join('; ')
    throw new Error(label + ' timed out on ' + location.pathname + '; alerts: ' + alert.slice(0, 400))
  }
  const tab = () => el('[data-testid="workbench-view-pitfall"]')
  const note = () => el('textarea[aria-label="坑点笔记正文"]')
  const pathId = () => /^\/threads\/([^/]+)\/?$/.exec(location.pathname)?.[1]
  async function openNote() {
    const t = await wait('pitfall tab', () => visible(tab()) && tab())
    t.click()
    return await wait('visible pitfall editor', () => visible(note()) && note())
  }
  if (step === 'import') {
    const input = await wait('today file input', () => el('[data-testid="today-quick-start"] input[type=file]:not(:disabled)'))
    // Supply the file to the real upload input; this does not test the native OS file picker.
    const transfer = new DataTransfer()
    transfer.items.add(new File([fixture.markdown], fixture.file, { type: 'text/markdown' }))
    input.files = transfer.files
    input.dispatchEvent(new Event('change', { bubbles: true }))
    const map = await wait('unorganized material on its map', () => {
      const m = el('[data-unit-list-status="unorganized"]')
      return visible(m) && /^\/analysis\/[^/]+$/.test(location.pathname) && m
    })
    const documentId = location.pathname.split('/').pop()
    // The sidebar has a different “组织教学”. Its action updates the sidebar, not this map.
    const organize = await wait('organize from the map', () => [...map.querySelectorAll('button')].find(
      (b) => visible(b) && !b.disabled && b.textContent.trim() === '组织教学'))
    organize.click()
    const unit = await wait('first organized unit', () => el('[data-unit-list-status="ready"] article[data-unit-id]'))
    const start = await wait('start this unit', () => [...unit.querySelectorAll('button')].find(
      (b) => visible(b) && !b.disabled && b.textContent.trim() === '开始学习'))
    const unitId = unit.dataset.unitId
    start.click()
    await wait('linked thread', () => pathId() && visible(tab()))
    return { threadId: pathId(), documentId, unitId }
  }
  if (step === 'save') {
    const editor = await openNote()
    const status = () => el('[data-testid="draft-save-status"]')?.title || ''
    const oldStatus = status()
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(editor, fixture.note)
    editor.dispatchEvent(new Event('input', { bubbles: true }))
    await wait('new saved note revision', () =>
      editor.value === fixture.note && status() !== oldStatus && /^已保存 rev\.\d+$/.test(status()))
    return status()
  }
  if (step === 'resume') {
    // The previous profile is deliberately gone: start at Home, not a stored or constructed deep link.
    const link = await wait('original thread in Home Continue', () => {
      return [...document.querySelectorAll('[data-testid="today-continue-list"] a[href]')].find(
        (a) => visible(a) && a.textContent.trim() && new URL(a.href).pathname === '/threads/' + fixture.threadId,
      )
    })
    link.click()
    await wait('original route after click', () => pathId() === fixture.threadId)
    const editor = await openNote()
    await wait('exact saved text in visible editor', () => visible(editor) && editor.value === fixture.note)
    return { thread: pathId(), passwordFields: document.querySelectorAll('input[type=password]').length }
  }
  if (step === 'draft') {
    const editor = await openNote()
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(editor, fixture.draft)
    editor.dispatchEvent(new Event('input', { bubbles: true }))
    await wait('draft text in editor', () => editor.value === fixture.draft)
    // The local draft autosaves on a 900ms debounce; wait past it so the caller can close the window.
    await new Promise((resolve) => setTimeout(resolve, 1500))
    return { draft: editor.value, status: el('[data-testid="draft-save-status"]')?.title || '' }
  }
  if (step === 'resume-draft') {
    const link = await wait('original thread in Home Continue', () => {
      return [...document.querySelectorAll('[data-testid="today-continue-list"] a[href]')].find(
        (a) => visible(a) && a.textContent.trim() && new URL(a.href).pathname === '/threads/' + fixture.threadId,
      )
    })
    link.click()
    await wait('original route after click', () => pathId() === fixture.threadId)
    const editor = await openNote()
    await wait('draft restored in visible editor', () => visible(editor) && editor.value === fixture.draft)
    return { thread: pathId(), text: editor.value }
  }
  throw new Error('Unknown resume note step: ' + step)
}
