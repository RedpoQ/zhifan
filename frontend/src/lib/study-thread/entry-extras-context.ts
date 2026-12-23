import { createContext, useContext } from 'react'

import type { StudyThreadEntryExtras } from '@/lib/clients/study-threads'

/**
 * The facts a workbench fills in after its first screen is readable (#1226).
 *
 * `pending` means the auxiliary read is still in flight. A pane that reads one of
 * these facts must wait for it rather than issuing its own request: the answer is
 * already on its way, and asking again would both cost a request and let the two
 * answers disagree.
 */
export type StudyThreadEntryExtrasState = {
  extras: StudyThreadEntryExtras | null
  pending: boolean
}

export const StudyThreadEntryExtrasContext = createContext<StudyThreadEntryExtrasState>({
  extras: null,
  pending: false,
})

export function useStudyThreadEntryExtras(): StudyThreadEntryExtrasState {
  return useContext(StudyThreadEntryExtrasContext)
}
