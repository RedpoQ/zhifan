export type HintStateName = 'shown' | 'not_recorded' | 'unknown'

export type HintStateScope = {
  kind?: string
  [key: string]: unknown
}

export type HintStateView = {
  state: HintStateName
  label?: string
  source?: string
  scope?: HintStateScope
  limitations?: string[]
  reason?: string
}

export const HINT_STATE_LABELS: Record<HintStateName, string> = {
  shown: '已展示',
  not_recorded: '明确未记录',
  unknown: '未知',
}

export function hintStateOfRecord(record: {
  hintState?: HintStateView | null
  hintUsed?: boolean | null
}): HintStateView | null {
  if (record.hintState) return record.hintState
  return null
}

export function hintStateLabel(view: HintStateView | null | undefined): string {
  if (!view) return HINT_STATE_LABELS.unknown
  return view.label ?? HINT_STATE_LABELS[view.state]
}
