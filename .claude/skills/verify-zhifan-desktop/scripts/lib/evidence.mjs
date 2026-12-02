/**
 * Evidence for one desktop run.
 *
 * The rule the browser skill already follows holds here: capture the action and
 * the state it produced, never just the last screen. A screenshot is the visible
 * half; the UI snapshot and the read-only database counts are the other half.
 */

import { appendFile, mkdir, readdir, readFile, rm, writeFile } from 'node:fs/promises'
import { execFile } from 'node:child_process'
import { existsSync } from 'node:fs'
import path from 'node:path'
import { promisify } from 'node:util'

import { sqliteQuery, tableCounts } from './run.mjs'
import { uiSnapshot } from './w3c.mjs'

const execFileAsync = promisify(execFile)

export class Evidence {
  constructor({ runDir, scenario }) {
    this.dir = path.join(runDir, 'evidence')
    this.runDir = runDir
    this.scenario = scenario
    this.counter = 0
    this.actions = path.join(this.dir, 'actions.jsonl')
    this.framesDir = path.join(this.dir, 'frames')
    this.recording = false
    this.proofs = []
  }

  async init() {
    await mkdir(this.dir, { recursive: true })
    await writeFile(this.actions, '')
  }

  async action(name, details = {}) {
    const row = { at: new Date().toISOString(), scenario: this.scenario, name, ...details }
    await appendFile(this.actions, `${JSON.stringify(row)}\n`)
    return row
  }

  async writeJson(name, value) {
    const file = path.join(this.dir, name)
    await writeFile(file, `${JSON.stringify(value, null, 2)}\n`)
    return file
  }

  async writeText(name, value) {
    const file = path.join(this.dir, name)
    await writeFile(file, value)
    return file
  }

  /**
   * A proof is a screenshot plus the same moment as text. Names are numbered so
   * a reviewer can follow the run in order without opening the action log.
   */
  async proof(session, name, details = {}) {
    this.counter += 1
    const base = `${String(this.counter).padStart(2, '0')}-${name}`
    const image = await session.screenshot()
    await writeFile(path.join(this.dir, `${base}.png`), Buffer.from(image, 'base64'))
    const snapshot = await uiSnapshot(session)
    await writeFile(
      path.join(this.dir, `${base}.ui.txt`),
      `${snapshot.title}\n${snapshot.url}\n\n${snapshot.lines.join('\n')}\n`,
    )
    this.proofs.push(base)
    if (this.recording) {
      await mkdir(this.framesDir, { recursive: true })
      this.frameIndex = (this.frameIndex ?? 0) + 1
      await writeFile(
        path.join(this.framesDir, `frame-${String(this.frameIndex).padStart(5, '0')}.png`),
        Buffer.from(await session.screenshot(), 'base64'),
      )
    }
    await this.action('proof', { artifact: base, url: snapshot.url, ...details })
    return base
  }

  /** Optional frame sequence so a reviewer can watch the run instead of reading it. */
  async startRecording(session, { intervalMs = 1200 } = {}) {
    await mkdir(this.framesDir, { recursive: true })
    this.recording = true
    let index = 0
    const tick = async () => {
      if (!this.recording) return
      try {
        const image = await session.screenshot()
        index += 1
        await writeFile(
          path.join(this.framesDir, `frame-${String(index).padStart(5, '0')}.png`),
          Buffer.from(image, 'base64'),
        )
      } catch {
        // A closed session ends the recording; the frames already written stay.
      }
      if (this.recording) this.timer = setTimeout(tick, intervalMs)
    }
    this.timer = setTimeout(tick, intervalMs)
  }

  async stopRecording() {
    this.recording = false
    if (this.timer) clearTimeout(this.timer)
    const frames = existsSync(this.framesDir) ? (await readdir(this.framesDir)).filter((f) => f.endsWith('.png')) : []
    let video = null
    if (frames.length > 1) {
      const output = path.join(this.dir, 'session.mp4')
      try {
        await execFileAsync('ffmpeg', [
          '-loglevel', 'error', '-y',
          '-framerate', '1',
          '-i', path.join(this.framesDir, 'frame-%05d.png'),
          '-vf', 'scale=trunc(iw/2)*2:trunc(ih/2)*2',
          '-pix_fmt', 'yuv420p',
          output,
        ])
        video = 'session.mp4'
      } catch (error) {
        video = `not assembled: ffmpeg unavailable (${String(error.message).split('\n')[0]})`
      }
    }
    return { frames: frames.length, video, framesDir: this.framesDir }
  }

  /**
   * Read-only database facts. `label` names the moment; the SQL is recorded so a
   * reviewer can rerun it against the kept scratch database.
   */
  async db(label, sql, params = []) {
    const rows = await sqliteQuery(this.runDir, sql, params)
    await this.writeJson(`db-${label}.json`, { label, sql, params, rows })
    return rows
  }

  async counts(label) {
    const counts = await tableCounts(this.runDir)
    await this.writeJson(`counts-${label}.json`, counts)
    await this.action('db-counts', { label, counts })
    return counts
  }

  async finish(result) {
    await this.writeJson('result.json', { scenario: this.scenario, ...result })
    await this.writeText(
      'summary.txt',
      [
        `scenario: ${this.scenario}`,
        `run-dir: ${this.runDir}`,
        `status: ${result.status}`,
        `proofs: ${this.proofs.length}`,
        ...(result.failure ? [`failure: ${result.failure}`] : []),
        ...(result.notes ?? []).map((note) => `note: ${note}`),
      ].join('\n') + '\n',
    )
  }

  /** Keep evidence, drop nothing: `prune` exists only for the frames directory. */
  async pruneFrames() {
    if (this.recording) return
    await rm(this.framesDir, { recursive: true, force: true })
  }
}

export async function readEvidenceSummary(runDir) {
  const dir = path.join(runDir, 'evidence')
  const files = existsSync(dir) ? await readdir(dir) : []
  let result = null
  if (files.includes('result.json')) {
    result = JSON.parse(await readFile(path.join(dir, 'result.json'), 'utf8'))
  }
  return { dir, files, result }
}
