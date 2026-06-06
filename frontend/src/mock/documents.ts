export type ProcessingDocument = {
  id: string
  title: string
  totalPages: number
  parsedPages: number
  chunkCount: number
  status: 'processing' | 'ready'
}

export const mockDocument: ProcessingDocument = {
  id: 'doc-001',
  title: '深度学习导论.pdf',
  totalPages: 64,
  parsedPages: 12,
  chunkCount: 48,
  status: 'processing' as const,
}

export const mockDocuments: ProcessingDocument[] = [
  mockDocument,
  {
    id: 'doc-002',
    title: '多媒体学习的认知原理.pdf',
    totalPages: 128,
    parsedPages: 128,
    chunkCount: 412,
    status: 'ready' as const,
  },
]
