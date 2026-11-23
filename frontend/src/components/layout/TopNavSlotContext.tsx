import { createContext, useContext } from 'react'

/**
 * Allows the active route page (e.g. StudyThreadPage) to portal its single-line
 * toolbar controls into AppShell's 36px TopNav center slot without duplicating headers.
 */
export const TopNavSlotContext = createContext<HTMLDivElement | null>(null)

export function useTopNavSlot(): HTMLDivElement | null {
  return useContext(TopNavSlotContext)
}
