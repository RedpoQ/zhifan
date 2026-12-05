/**
 * Evidence for one desktop run.
 *
 * The rule the browser skill already follows holds here: capture the action and
 * the state it produced, never just the last screen. A screenshot is the visible
 * half; the UI snapshot and the read-only database counts are the other half.
 */

import { appendFile, mkdir, readdir, readFile, rm, writeFile } from 'node:fs/promises'
import { execFile } from 'node:child_process'
import { existsSync, statSync } from 'node:fs'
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
    this.session = null
    this.frameIndex = 0
    //: One row per captured frame, so a reviewer can jump to the action that
    //: produced it instead of scrubbing a directory of identically named PNGs.
    this.frameLog = []
    this.actionCount = 0
  }

  async init() {
    await mkdir(this.dir, { recursive: true })
    await writeFile(this.actions, '')
  }

  async action(name, details = {}) {
    const row = { at: new Date().toISOString(), scenario: this.scenario, name, ...details }
    await appendFile(this.actions, `${JSON.stringify(row)}\n`)
    this.actionCount += 1
    return row
  }

  /**
   * Capture one frame and remember which action it followed.
   *
   * Frames are only captured while recording. `afterAction` is the index of the
   * last row in `actions.jsonl` (1-based, 0 = before the first action), which is
   * what makes `frames.json` readable next to the action log.
   */
  async captureFrame() {
    if (!this.recording || !this.session) return null
    await mkdir(this.framesDir, { recursive: true })
    // The interval tick and a proof can overlap: both await the screenshot, so the
    // index has to be captured before the await or the two rows disagree with the
    // file names on disk.
    const index = ++this.frameIndex
    const name = `frame-${String(index).padStart(5, '0')}.png`
    try {
      const image = await this.session.screenshot()
      await writeFile(path.join(this.framesDir, name), Buffer.from(image, 'base64'))
    } catch {
      // A closed session ends the recording; the frames already written stay.
      return null
    }
    const row = {
      frame: index,
      at: new Date().toISOString(),
      afterAction: this.actionCount,
      path: `frames/${name}`,
      bytes: statSync(path.join(this.framesDir, name)).size,
    }
    this.frameLog.push(row)
    return row
  }

  /**
   * One scenario inside a journey that proves more than one promise.
   *
   * #442 is two acceptance items (a wrong answer is queued across a restart, and
   * the learner can resume that card the next time), so one flat directory of
   * numbered proofs would force a reader to guess which proof answers which item.
   * A scope is a full Evidence in its own subdirectory: its own numbering, its
   * own `actions.jsonl`, its own `db-*.json`. Nothing about the parent changes,
   * so a single-promise journey reads exactly as before.
   */
  async scope(name, { title } = {}) {
    const child = new Evidence({ runDir: this.runDir, scenario: `${this.scenario}/${name}` })
    child.dir = path.join(this.dir, name)
    await child.init()
    if (title) await child.writeText('scenario.txt', `${title}\n`)
    this.scopes = [...(this.scopes ?? []), child]
    return child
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
    if (this.recording) await this.captureFrame()
    await this.action('proof', { artifact: base, url: snapshot.url, ...details })
    return base
  }

  /**
   * A proof from a driver that hands over the image and the text itself.
   *
   * The Windows lane reads a UIA tree, not a WebDriver session, so the same
   * artifact contract (`NN-name.png` next to `NN-name.ui.txt`) is assembled here
   * instead of duplicating its numbering at the call site.
   */
  async proofFrom(name, { image, text, details = {} }) {
    this.counter += 1
    const base = `${String(this.counter).padStart(2, '0')}-${name}`
    await writeFile(path.join(this.dir, `${base}.png`), Buffer.from(image, 'base64'))
    await writeFile(path.join(this.dir, `${base}.ui.txt`), text)
    this.proofs.push(base)
    await this.action('proof', { artifact: base, ...details })
    return base
  }

  /** Optional frame sequence so a reviewer can watch the run instead of reading it. */
  async startRecording(session, { intervalMs = 1200, maxFrames = 600 } = {}) {
    await mkdir(this.framesDir, { recursive: true })
    this.session = session
    this.recording = true
    this.intervalMs = intervalMs
    this.maxFrames = maxFrames
    const tick = async () => {
      if (!this.recording) return
      if (this.frameIndex >= this.maxFrames) {
        // A bounded run: a scenario that hangs must not fill the disk, and the
        // reason belongs in the evidence rather than in a silent truncation.
        await this.action('recording-stopped', {
          reason: `frame cap reached (${this.maxFrames})`,
          frames: this.frameIndex,
        })
        this.recording = false
        return
      }
      await this.captureFrame()
      if (this.recording) this.timer = setTimeout(tick, intervalMs)
    }
    this.timer = setTimeout(tick, intervalMs)
  }

  async stopRecording() {
    this.recording = false
    if (this.timer) clearTimeout(this.timer)
    const frames = existsSync(this.framesDir) ? (await readdir(this.framesDir)).filter((f) => f.endsWith('.png')) : []
    let video = null
    let videoNote = 'single frame; nothing to assemble'
    if (frames.length > 1) {
      // webm rather than mp4: VP8/VP9 encoders come with ffmpeg itself, while
      // H.264 often depends on a separately installed encoder library.
      const output = path.join(this.dir, 'session.webm')
      try {
        await execFileAsync('ffmpeg', [
          '-loglevel', 'error', '-y',
          '-framerate', '1',
          '-i', path.join(this.framesDir, 'frame-%05d.png'),
          '-vf', 'scale=trunc(iw/2)*2:trunc(ih/2)*2',
          '-c:v', 'libvpx-vp9', '-b:v', '0', '-crf', '40', '-pix_fmt', 'yuv420p',
          output,
        ])
        video = 'session.webm'
        videoNote = 'assembled from the frame sequence'
      } catch (error) {
        videoNote = `not assembled: ffmpeg unavailable (${String(error.message).split('\n')[0]})`
      }
    }
    this.video = video
    this.videoNote = videoNote
    await this.writeJson('frames.json', {
      scenario: this.scenario,
      intervalMs: this.intervalMs ?? null,
      frameCount: frames.length,
      video,
      videoNote,
      frames: this.frameLog,
    })
    return { frames: frames.length, video, videoNote, framesDir: this.framesDir, index: 'frames.json' }
  }

  /**
   * Frames are the heavy part of the evidence; keep them proportional to the run.
   *
   * A passing run only needs the first and last frame: the interesting question
   * is "did it end where it should", and `frames.json` still records every frame
   * that was captured together with the action it followed. A failing run keeps
   * everything, because the moment it went wrong is the whole point.
   */
  async applyRetention(status) {
    if (!this.recording && this.frameLog.length === 0) return { removed: 0, kept: 0 }
    await this.writeJson('frames.json', {
      scenario: this.scenario,
      intervalMs: this.intervalMs ?? null,
      frameCount: this.frameLog.length,
      video: this.video ?? null,
      videoNote: this.videoNote ?? null,
      frames: this.frameLog,
    })
    if (status === 'PASS' && this.frameLog.length > 2) {
      const keep = new Set([this.frameLog[0].path, this.frameLog[this.frameLog.length - 1].path])
      let removed = 0
      for (const frame of this.frameLog) {
        if (keep.has(frame.path)) continue
        await rm(path.join(this.dir, frame.path), { force: true })
        removed += 1
      }
      return { removed, kept: keep.size, policy: 'PASS keeps the first and last frame only' }
    }
    return { removed: 0, kept: this.frameLog.length, policy: `${status} keeps every frame` }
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
