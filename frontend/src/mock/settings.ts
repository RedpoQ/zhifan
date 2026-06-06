export type RetrievalProviderOption = {
  id: string
  label: string
}

export type MockSettings = {
  deepseek: {
    apiBaseUrl: string
    apiKey: string
    defaultModel: string
    qualityModel: string
    thinkingMode: boolean
  }
  retrieval: {
    mode: string
    advancedExpandedByDefault: boolean
    semanticRetrievalEnabled: boolean
    provider: string
    providerOptions: RetrievalProviderOption[]
    apiBaseUrl: string
    apiKey: string
    modelName: string
    topK: number
    chunkSize: number
    chunkOverlap: number
  }
  document: {
    storagePath: string
    localIndexPath: string
    autoExtractMetadata: boolean
  }
}

export const mockSettings: MockSettings = {
  deepseek: {
    apiBaseUrl: 'https://api.deepseek.com',
    apiKey: 'sk-local-study-only',
    defaultModel: 'deepseek-v4-flash',
    qualityModel: 'deepseek-v4-pro',
    thinkingMode: false,
  },
  retrieval: {
    mode: '本地关键词检索',
    advancedExpandedByDefault: false,
    semanticRetrievalEnabled: false,
    provider: '阿里云百炼 text-embedding-v4',
    providerOptions: [
      { id: 'bailian', label: '阿里云百炼 text-embedding-v4' },
      { id: 'doubao', label: '火山方舟 Doubao-embedding' },
      { id: 'bge-m3', label: '本地 BGE-M3' },
    ],
    apiBaseUrl: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    apiKey: 'sk-semantic-placeholder',
    modelName: 'text-embedding-v4',
    topK: 6,
    chunkSize: 800,
    chunkOverlap: 120,
  },
  document: {
    storagePath: '~/Documents/zhifan/documents',
    localIndexPath: '~/Documents/zhifan/indexes',
    autoExtractMetadata: true,
  },
}
