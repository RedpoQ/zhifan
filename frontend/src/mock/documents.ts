export const mockDocument = {
  id: 'doc-001',
  title: '深度学习导论.pdf',
  totalPages: 64,
  parsedPages: 12,
  chunkCount: 48,
  status: 'processing' as const,
  progress: 0.36,
}

export const mockDocuments = [
  mockDocument,
  {
    id: 'doc-002',
    title: '多媒体学习的认知原理.pdf',
    totalPages: 128,
    parsedPages: 128,
    chunkCount: 412,
    status: 'ready' as const,
    progress: 1,
  },
]
