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
 *   note <text>             append one line to evidence/explore/exploration.md
 *   back | url | api <path> navigate history / print the URL / read a GET over IPC
 *   quit
 */

import { mkdir, appendFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import readline from 'node:readline'

import { WebDriverSession, apiGet, uiSnapshot } from './lib/w3c.mjs'
import { readState } from './lib/run.mjs'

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
await mkdir(evidenceDir, { recursive: true })
const journal = path.join(evidenceDir, 'exploration.md')
await writeFile(journal, `# 探索记录 ${new Date().toISOString()}\n\n候选 ${state.candidate?.head ?? 'unknown'}\n\n`)

let proofIndex = 0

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
  await appendFile(journal, `- ${new Date().toISOString()} shot ${base} (${snapshot.url})\n`)
  console.log(`saved evidence/explore/${base}.png`)
}

const help = `ui | click <css> | type <css> <text> | file <css> <path> | shot <name> | note <text> | back | url | api <path> | quit`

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
        const element = await session.findElement(rest.join(' '))
        await session.click(element)
        await new Promise((resolve) => setTimeout(resolve, 400))
        await printUi()
        return true
      }
      case 'type': {
        const css = rest.shift()
        const text = rest.join(' ')
        const element = await session.findElement(css)
        await session.clear(element)
        await session.sendKeys(element, text)
        console.log(`typed into ${css}`)
        return true
      }
      case 'file': {
        const css = rest.shift()
        const element = await session.findElement(css)
        await session.sendKeys(element, rest.join(' '))
        console.log(`attached ${rest.join(' ')} to ${css}`)
        return true
      }
      case 'shot':
        await proof(rest[0] ?? `step-${proofIndex + 1}`)
        return true
      case 'note':
        await appendFile(journal, `- ${new Date().toISOString()} ${rest.join(' ')}\n`)
        console.log('noted')
        return true
      case 'back':
        await session.back()
        await new Promise((resolve) => setTimeout(resolve, 400))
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

console.log(`\njournal: ${journal}`)
process.exit(0)
