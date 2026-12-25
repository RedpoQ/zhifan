import type { StudyThreadDraftSnapshot, StudyThreadDraftStore } from './draft-persistence'
import { hasPitfallEntry } from './pitfall-notes'

export type PracticeNoteSyncState = {
  available: boolean
  body: string
  dirty: boolean
  saving: boolean
  saveError: string | null
  hasConflict: boolean
  onRetrySave?: () => void
}

export function practiceNoteSyncFromDraft(input: {
  available: boolean
  draft: StudyThreadDraftSnapshot
  onRetrySave?: () => void
}): PracticeNoteSyncState {
  const { draft } = input
  return {
    available: input.available && draft.noteId !== null,
    body: draft.body,
    dirty: draft.dirty,
    saving: draft.saving,
    saveError: draft.saveError,
    hasConflict: draft.hasConflict,
    onRetrySave: input.onRetrySave,
  }
}

export function appendPracticePitfallToNote(input: {
  store: Pick<StudyThreadDraftStore, 'getSnapshot' | 'edit'>
  threadId: string
  noteId: string | null
  text: string
}): boolean {
  const trimmed = input.text.trim()
  if (!input.threadId || !input.noteId || !trimmed) return false
  const snapshot = input.store.getSnapshot(input.noteId)
  if (snapshot.noteId !== input.noteId) return false
  if (hasPitfallEntry(snapshot.body, trimmed)) return true
  const nextBody = snapshot.body.trim() ? `${snapshot.body.trimEnd()}\n\n${trimmed}` : trimmed
  input.store.edit(input.threadId, input.noteId, { body: nextBody })
  return true
}
