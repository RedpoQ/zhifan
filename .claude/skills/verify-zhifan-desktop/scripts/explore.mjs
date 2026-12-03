#!/usr/bin/env node
/**
 * Exploratory driver: a small REPL for "first-time user" testing.
 *
 * Run it against a live run directory (see `harness.mjs launch`) and walk the app
 * by the names on the screen. It deliberately offers no shortcuts: no direct
 * database writes, no internal setters, no scenario hints. What you see in `ui`
 * is what a user sees.
 *
 *   ui                      print the interactive structure of the current screen
 *   click <css>             click the first matching element
 *   type <css> <text>       clear and type into a field
 *   file <css> <path>       attach a file to a real file input
 *   shot <name>             save a screenshot + structure under evidence/explore/
 *   step <intent>           start a path step: what you were trying to do
 *   expect <text>           what you expected to happen
 *   actual <text>           what actually happened
 *   obstacle <category> <text>
 *                           record an obstacle; category is one of
 *                           cannot-complete | needs-guessing | copy-unclear |
 *                           visual-anomaly | needs-model
 *   note <text>             free-form line (kept, but not part of the structure)
 *   back | url | api <path> navigate history / print the URL / read a GET over IPC
 *   quit
 *
 * Output is two files under `evidence/explore/`:
 *
 *   exploration.md    the fixed structure a human reads
 *   exploration.json  the same facts for tools (`explore-to-issue.mjs`)
 *
 * An exploratory run is NOT regression evidence: it has no assertions to pass or
 * fail. It produces candidates for a human to triage.
 */

import { mkdir, writeFile } from 'node:fs/promises'
import path from 'node:path'
import readline from 'node:readline'

import { WebDriverSession, apiGet, uiSnapshot } from './lib/w3c.mjs'
import { readState } from './lib/run.mjs'

/** The five obstacle classes; each maps to how a triager should treat it. */
export const OBSTACLE_CATEGORIES = {
  'cannot-complete': '无法完成：走到这一步就卡住，没有别的路径',
  'needs-guessing': '需要猜：界面没说，只能靠试',
  'copy-unclear': '文案看不懂：字都在，但不知道要我做什么',
  'visual-anomaly': '视觉异常：重叠、截断、闪动、对齐错位',
  'needs-model': '需要模型：只有配了 Provider 才能继续',
}

const runDirArg = process.argv[2]
if (!runDirArg) {
  console.error('usage: explore.mjs <run-dir>')
  process.exit(2)
}

const state = await readState(runDirArg)
if (!state) {
  console.error(`no state.json in ${runDirArg}; run "harness.mjs launch" first`)
  process.exit(2)
}

const session = new WebDriverSession({ port: state.port, sessionId: state.sessionId })
const evidenceDir = path.join(path.resolve(runDirArg), 'evidence/explore')
const journal = path.join(evidenceDir, 'exploration.md')
const machine = path.join(evidenceDir, 'exploration.json')
await mkdir(evidenceDir, { recursive: true })

let proofIndex = 0
const steps = []
const obstacles = []
const notes = []

/** Read the facts that make one exploration comparable to another. */
async function environment() {
  const facts = await session.executeSync(`return {
    width: window.innerWidth,
    height: window.innerHeight,
    theme: document.documentElement.getAttribute('data-theme') || 'default',
    reducedMotion: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
    focused: document.documentElement.getAttribute('data-window-focused') || 'n/a',
  }`, [])
  return {
    candidate: state.candidate?.head ?? 'unknown',
    candidateDirty: state.candidate?.dirty ?? null,
    binary: state.binary?.path ?? null,
    appUrl: state.appUrl ?? null,
    startedAt: startedAt,
    ...facts,
  }
}
const startedAt = new Date().toISOString()
let env = null

function current() {
  return steps.length > 0 ? steps[steps.length - 1] : null
}

/**
 * Rewrite both output files from the in-memory facts.
 *
 * Rewriting rather than appending is what makes the structure fixed: an appended
 * journal drifts into a different shape every run, which is exactly why the
 * earlier version could not be compared or turned into an issue.
 */
async function flush() {
  if (!env) env = await environment()
  const lines = []
  lines.push(`# 探索记录 ${env.startedAt}`)
  lines.push('')
  lines.push('> 探索性运行没有断言，不构成回归证据。它产出的是供人分流的问题候选。')
  lines.push('')
  lines.push('## 环境')
  lines.push('')
  lines.push('| 项 | 值 |')
  lines.push('| --- | --- |')
  lines.push(`| 候选 | \`${env.candidate}\`${env.candidateDirty ? '（工作区有未提交改动）' : ''} |`)
  lines.push(`| 二进制 | \`${env.binary ?? 'unknown'}\` |`)
  lines.push(`| 窗口 | ${env.width}×${env.height} |`)
  lines.push(`| 主题 | ${env.theme} |`)
  lines.push(`| 减弱动效 | ${env.reducedMotion ? '开' : '关'} |`)
  lines.push(`| 窗口聚焦 | ${env.focused} |`)
  lines.push('')
  lines.push('## 走过的路径')
  lines.push('')
  if (steps.length === 0) {
    lines.push('（还没有记录任何一步：用 `step <意图>` 开始）')
    lines.push('')
  }
  for (const [index, step] of steps.entries()) {
    lines.push(`### ${index + 1}. ${step.intent}`)
    lines.push('')
    if (step.actions.length > 0) {
      lines.push('操作：')
      for (const action of step.actions) lines.push(`- \`${action}\``)
      lines.push('')
    }
    if (step.expect) lines.push(`期望：${step.expect}`, '')
    if (step.actual) lines.push(`实际：${step.actual}`, '')
    if (step.shots.length > 0) {
      lines.push(`截图：${step.shots.map((shot) => `[${shot}](${shot}.png)`).join('、')}`)
      lines.push('')
    }
  }
  lines.push('## 障碍清单')
  lines.push('')
  if (obstacles.length === 0) {
    lines.push('（没有记录障碍）')
  } else {
    lines.push('| # | 类别 | 描述 | 所在步骤 |')
    lines.push('| --- | --- | --- | --- |')
    for (const [index, obstacle] of obstacles.entries()) {
      const where = obstacle.step ? `第 ${obstacle.step} 步` : '未归属'
      lines.push(`| ${index + 1} | \`${obstacle.category}\` | ${obstacle.text} | ${where} |`)
    }
    lines.push('')
    for (const [index, obstacle] of obstacles.entries()) {
      lines.push(`### 障碍 ${index + 1}：${obstacle.text}`)
      lines.push('')
      lines.push(`- 类别：\`${obstacle.category}\`（${OBSTACLE_CATEGORIES[obstacle.category]}）`)
      if (obstacle.step) lines.push(`- 最小复现：\`${steps[obstacle.step - 1].intent}\``)
      if (obstacle.shots.length > 0) {
        lines.push(`- 截图：${obstacle.shots.map((shot) => `[${shot}](${shot}.png)`).join('、')}`)
      }
      lines.push('')
    }
  }
  if (notes.length > 0) {
    lines.push('## 随手记录')
    lines.push('')
    for (const note of notes) lines.push(`- ${note}`)
    lines.push('')
  }
  await writeFile(journal, `${lines.join('\n')}`)
  await writeFile(machine, `${JSON.stringify({ environment: env, steps, obstacles, notes }, null, 2)}\n`)
}

async function printUi() {
  const snapshot = await uiSnapshot(session)
  console.log(`\n${snapshot.title}\n${snapshot.url}\n`)
  console.log(snapshot.lines.join('\n'))
}

async function proof(name) {
  proofIndex += 1
  const base = `${String(proofIndex).padStart(2, '0')}-${name}`
  const image = await session.screenshot()
  await writeFile(path.join(evidenceDir, `${base}.png`), Buffer.from(image, 'base64'))
  const snapshot = await uiSnapshot(session)
  await writeFile(path.join(evidenceDir, `${base}.ui.txt`), `${snapshot.title}\n${snapshot.url}\n\n${snapshot.lines.join('\n')}\n`)
  const step = current()
  if (step) step.shots.push(base)
  const pending = obstacles[obstacles.length - 1]
  if (pending && pending.shots.length === 0 && !pending.finalised) pending.shots.push(base)
  await flush()
  console.log(`saved evidence/explore/${base}.png`)
  return base
}

const help = `ui | click <css> | type <css> <text> | file <css> <path> | shot <name> | step <intent> | expect <text> | actual <text> | obstacle <category> <text> | note <text> | back | url | api <path> | quit`

/** Run one command line. Returns false when the session should end. */
async function handle(line) {
  const [command, ...rest] = line.trim().split(/\s+/)
  try {
    switch (command) {
      case '':
        return true
      case 'ui':
        await printUi()
        return true
      case 'click': {
        const css = rest.join(' ')
        const element = await session.findElement(css)
        await session.click(element)
        await new Promise((resolve) => setTimeout(resolve, 400))
        if (current()) current().actions.push(`click ${css}`)
        await flush()
        await printUi()
        return true
      }
      case 'type': {
        const css = rest.shift()
        const text = rest.join(' ')
        const element = await session.findElement(css)
        await session.clear(element)
        await session.sendKeys(element, text)
        if (current()) current().actions.push(`type ${css} = ${JSON.stringify(text)}`)
        await flush()
        console.log(`typed into ${css}`)
        return true
      }
      case 'file': {
        const css = rest.shift()
        const element = await session.findElement(css)
        await session.sendKeys(element, rest.join(' '))
        if (current()) current().actions.push(`file ${css} ← ${rest.join(' ')}`)
        await flush()
        console.log(`attached ${rest.join(' ')} to ${css}`)
        return true
      }
      case 'shot':
        await proof(rest[0] ?? `step-${proofIndex + 1}`)
        return true
      case 'step': {
        const intent = rest.join(' ')
        if (!intent) {
          console.log(`usage: step <你想完成的动作>`)
          return true
        }
        steps.push({ intent, actions: [], expect: null, actual: null, shots: [], at: new Date().toISOString() })
        await flush()
        console.log(`step ${steps.length}: ${intent}`)
        return true
      }
      case 'expect':
        if (!current()) {
          console.log('先 `step <意图>` 再写期望')
          return true
        }
        current().expect = rest.join(' ')
        await flush()
        return true
      case 'actual':
        if (!current()) {
          console.log('先 `step <意图>` 再写实际')
          return true
        }
        current().actual = rest.join(' ')
        await flush()
        return true
      case 'obstacle': {
        const category = rest.shift()
        if (!category || !(category in OBSTACLE_CATEGORIES)) {
          console.log(`usage: obstacle <${Object.keys(OBSTACLE_CATEGORIES).join('|')}> <描述>`)
          return true
        }
        const text = rest.join(' ')
        if (!text) {
          console.log('还需一句描述，说明卡在哪')
          return true
        }
        // An obstacle borrows the screenshots already taken in the step it was
        // found in: those frames are the state the reporter was looking at, and
        // without them the draft has nothing to show.
        const step = current()
        obstacles.push({
          category,
          text,
          step: steps.length > 0 ? steps.length : null,
          shots: step ? [...step.shots] : [],
          at: new Date().toISOString(),
        })
        await flush()
        console.log(`obstacle ${obstacles.length}: ${category} — ${text}`)
        return true
      }
      case 'note':
        notes.push(`${new Date().toISOString()} ${rest.join(' ')}`)
        await flush()
        console.log('noted')
        return true
      case 'back':
        await session.back()
        await new Promise((resolve) => setTimeout(resolve, 400))
        if (current()) current().actions.push('back')
        await flush()
        await printUi()
        return true
      case 'url':
        console.log(await session.getUrl())
        return true
      case 'api': {
        const result = await apiGet(session, rest[0], null)
        console.log(JSON.stringify(result.json ?? result.body, null, 2).slice(0, 4000))
        return true
      }
      case 'quit':
      case 'exit':
        return false
      default:
        console.log(`unknown command. ${help}`)
        return true
    }
  } catch (error) {
    console.log(`ERROR ${error.message}`)
    return true
  }
}

console.log('探索模式：不读源码找路径，先按屏幕上的名字走。命令：', help)
env = await environment()
await flush()
await printUi()

if (process.stdin.isTTY) {
  const rl = readline.createInterface({ input: process.stdin, output: process.stdout, prompt: 'explore> ' })
  rl.prompt()
  for await (const line of rl) {
    if (!(await handle(line))) {
      rl.close()
      break
    }
    rl.prompt()
  }
} else {
  // Piped input (scripts, agents): read every line first, then run them in order.
  const input = await new Promise((resolve) => {
    let buffer = ''
    process.stdin.on('data', (chunk) => { buffer += chunk })
    process.stdin.on('end', () => resolve(buffer))
  })
  for (const line of input.split('\n')) {
    if (!(await handle(line))) break
  }
}

await flush()
console.log(`\njournal: ${journal}`)
console.log(`machine: ${machine}`)
process.exit(0)
