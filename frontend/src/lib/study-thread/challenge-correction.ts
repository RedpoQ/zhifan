/**
 * Read the learner-facing correction out of one stored model feedback body (#709).
 *
 * The backend owns the correction and writes it once into the append-only feedback
 * row (`study_thread_coaching.render_correction_body`). The submit receipt and a
 * reload carry the same body, so parsing it here is the one derivation both views
 * share; nothing is stored or invented on the client.
 */
export type ChallengeTransferQuestion = {
  prompt: string
  questionId: string
}

export type ChallengeCorrection = {
  cause: string
  correction: string
  approach: string | null
  transfer: ChallengeTransferQuestion | null
}

const CAUSE_PREFIX = '错因：'
const FIX_MARKER = '\n纠正：'
const APPROACH_MARKER = '\n换一种讲法：'
const TRANSFER_MARKER = '\n迁移题（'
const TRANSFER_ID_MARKER = '\n迁移题题目标识：'

export function parseChallengeCorrection(body: string): ChallengeCorrection | null {
  const text = body.trim()
  if (!text.startsWith(CAUSE_PREFIX)) return null
  const fixIndex = text.indexOf(FIX_MARKER, CAUSE_PREFIX.length)
  if (fixIndex < 0) return null
  const cause = text.slice(CAUSE_PREFIX.length, fixIndex).trim()
  const fixStart = fixIndex + FIX_MARKER.length
  const approachIndex = text.indexOf(APPROACH_MARKER, fixStart)
  const transferIndex = text.indexOf(TRANSFER_MARKER, fixStart)
  const nextMarkers = [approachIndex, transferIndex].filter((index) => index >= 0)
  const fixEnd = nextMarkers.length > 0 ? Math.min(...nextMarkers) : text.length
  const correction = text.slice(fixStart, fixEnd).trim()
  if (!cause || !correction) return null

  let approach: string | null = null
  if (approachIndex >= 0 && approachIndex === fixEnd) {
    const approachEnd =
      transferIndex > approachIndex ? transferIndex : text.length
    const value = text.slice(approachIndex + APPROACH_MARKER.length, approachEnd).trim()
    if (value) approach = value
  }

  let transfer: ChallengeTransferQuestion | null = null
  if (transferIndex >= fixStart) {
    const labelEnd = text.indexOf('）：', transferIndex + TRANSFER_MARKER.length)
    const idIndex = text.indexOf(TRANSFER_ID_MARKER, transferIndex)
    if (labelEnd >= 0 && idIndex > labelEnd) {
      const prompt = text.slice(labelEnd + 2, idIndex).trim()
      const questionId = text.slice(idIndex + TRANSFER_ID_MARKER.length).split('\n')[0].trim()
      if (prompt && questionId) transfer = { prompt, questionId }
    }
  }

  return { cause, correction, approach, transfer }
}
