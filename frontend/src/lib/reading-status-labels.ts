import type { ReadingResponse } from '@/lib/api-types'

const LABELS: Record<ReadingResponse['status'], string> = {
  RESOLVED: '来源已定位',
  PAGE_SCOPE: '页级范围提取',
  UNLOCATABLE: '无法定位原文',
}

export function readingStatusLabel(status: ReadingResponse['status']): string {
  return LABELS[status] ?? '定位状态未识别'
}
