import { createContext, useContext } from 'react'

import type { StudyThreadBootstrap } from '@/lib/clients/study-threads'

export const StudyThreadBootstrapContext = createContext<StudyThreadBootstrap | null>(null)

export function useStudyThreadBootstrap(): StudyThreadBootstrap | null {
  return useContext(StudyThreadBootstrapContext)
}
